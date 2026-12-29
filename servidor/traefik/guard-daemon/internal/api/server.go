package api

import (
	"bufio"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/GustavoMartins123/guard-daemon/internal/ipkey"
	"github.com/GustavoMartins123/guard-daemon/internal/store"
)

type Server struct {
	store *store.Store
	token string
}

func NewHandler(s *store.Store, bearerToken string) http.Handler {
	srv := &Server{store: s, token: bearerToken}
	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", srv.handleHealthz)
	mux.HandleFunc("/metrics", srv.handleMetrics)
	mux.HandleFunc("/v1/sync", srv.handleSync)
	mux.HandleFunc("/v1/events", srv.handleEvents)
	mux.HandleFunc("/v1/bans", srv.handleBans)
	mux.HandleFunc("/v1/ban", srv.handleBan)
	mux.HandleFunc("/v1/unban", srv.handleUnban)
	mux.HandleFunc("/v1/allowlist", srv.handleAllowlist)
	if bearerToken == "" {
		return mux
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/healthz" {
			mux.ServeHTTP(w, r)
			return
		}
		auth := r.Header.Get("Authorization")
		if !strings.HasPrefix(auth, "Bearer ") {
			writeError(w, http.StatusUnauthorized, "unauthorized")
			return
		}
		provided := strings.TrimPrefix(auth, "Bearer ")
		if subtle.ConstantTimeCompare([]byte(provided), []byte(srv.token)) != 1 {
			writeError(w, http.StatusUnauthorized, "unauthorized")
			return
		}
		mux.ServeHTTP(w, r)
	})
}

func (s *Server) handleHealthz(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	m := s.store.Metrics()
	writeJSON(w, http.StatusOK, map[string]any{
		"status":      "ok",
		"epoch":       m.Epoch,
		"seq":         m.Seq,
		"active_bans": m.ActiveBans,
		"wal_bytes":   m.WALBytes,
	})
}

func (s *Server) handleMetrics(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	m := s.store.Metrics()
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	bw := bufio.NewWriter(w)
	fmt.Fprintf(bw, "# TYPE guard_active_bans gauge\nguard_active_bans %d\n", m.ActiveBans)
	fmt.Fprintf(bw, "# TYPE guard_tracked_clients gauge\nguard_tracked_clients %d\n", m.TrackedClients)
	fmt.Fprintf(bw, "# TYPE guard_offender_histories gauge\nguard_offender_histories %d\n", m.OffenderHistories)
	fmt.Fprintf(bw, "# TYPE guard_events_received_total counter\nguard_events_received_total %d\n", m.EventsReceivedTotal)
	fmt.Fprintf(bw, "# TYPE guard_bans_issued_total counter\nguard_bans_issued_total %d\n", m.BansIssuedTotal)
	fmt.Fprintf(bw, "# TYPE guard_bans_expired_total counter\nguard_bans_expired_total %d\n", m.BansExpiredTotal)
	fmt.Fprintf(bw, "# TYPE guard_unbans_total counter\nguard_unbans_total %d\n", m.UnbansTotal)
	fmt.Fprintf(bw, "# TYPE guard_allowlist_skipped_total counter\nguard_allowlist_skipped_total %d\n", m.AllowlistSkippedTotal)
	fmt.Fprintf(bw, "# TYPE guard_wal_bytes gauge\nguard_wal_bytes %d\n", m.WALBytes)
	fmt.Fprintf(bw, "# TYPE guard_wal_sync_errors_total counter\nguard_wal_sync_errors_total %d\n", m.WALSyncErrorsTotal)
	fmt.Fprintf(bw, "# TYPE guard_compactions_total counter\nguard_compactions_total %d\n", m.CompactionsTotal)
	fmt.Fprintf(bw, "# TYPE guard_memory_bytes gauge\nguard_memory_bytes %d\n", m.MemoryBytes)
	fmt.Fprintf(bw, "# TYPE guard_memory_pressure_evictions_total counter\nguard_memory_pressure_evictions_total %d\n", m.MemoryPressureEvictionsTotal)
	fmt.Fprintf(bw, "# TYPE guard_epoch gauge\nguard_epoch{epoch=%q} 1\n", m.Epoch)
	_ = bw.Flush()
}

func (s *Server) handleSync(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	q := r.URL.Query()
	epoch := q.Get("epoch")
	var sinceSeq uint64
	if raw := q.Get("since_seq"); raw != "" {
		v, err := strconv.ParseUint(raw, 10, 64)
		if err != nil {
			writeError(w, http.StatusBadRequest, "invalid since_seq")
			return
		}
		sinceSeq = v
	}
	wait := 15 * time.Second
	if raw := q.Get("wait_ms"); raw != "" {
		ms, err := strconv.ParseInt(raw, 10, 64)
		if err != nil || ms < 0 {
			writeError(w, http.StatusBadRequest, "invalid wait_ms")
			return
		}
		wait = time.Duration(ms) * time.Millisecond
	}
	resp := s.store.Sync(r.Context(), epoch, sinceSeq, wait)
	writeJSON(w, http.StatusOK, resp)
}

func (s *Server) handleEvents(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	defer r.Body.Close()
	var req struct {
		BatchID string             `json:"batch_id"`
		Events  []store.EventInput `json:"events"`
	}
	dec := json.NewDecoder(r.Body)
	if err := dec.Decode(&req); err != nil {
		writeError(w, http.StatusBadRequest, "invalid json")
		return
	}
	upserts, skipped, rejected, seq := s.store.IngestEvents(req.BatchID, req.Events)
	writeJSON(w, http.StatusOK, map[string]any{
		"epoch":    s.store.Epoch(),
		"seq":      seq,
		"upserts":  upserts,
		"skipped":  skipped,
		"rejected": rejected,
	})
}

func (s *Server) handleBans(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	q := r.URL.Query()
	scope := q.Get("scope")
	includeExpired := q.Get("include_expired") == "true" || q.Get("include_expired") == "1"
	bans, seq := s.store.ListBans(scope, includeExpired)

	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusOK)
	bw := bufio.NewWriter(w)
	fmt.Fprintf(bw, `{"epoch":%q,"seq":%d,"bans":[`, s.store.Epoch(), seq)
	for i := range bans {
		if i > 0 {
			_ = bw.WriteByte(',')
		}
		if raw, err := json.Marshal(&bans[i]); err == nil {
			_, _ = bw.Write(raw)
		}
	}
	_, _ = bw.WriteString("]}")
	_ = bw.Flush()
}

func (s *Server) handleBan(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	defer r.Body.Close()
	var req struct {
		Target   string `json:"target"`
		Scope    string `json:"scope"`
		Duration string `json:"duration"`
		Reason   string `json:"reason"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeError(w, http.StatusBadRequest, "invalid json")
		return
	}
	rawDur := strings.TrimSpace(strings.ToLower(req.Duration))
	permanent := rawDur == "0" || rawDur == "permanent"
	var dur time.Duration
	if !permanent {
		if rawDur == "" {
			rawDur = "1h"
		}
		parsed, err := time.ParseDuration(rawDur)
		if err != nil || parsed <= 0 {
			writeError(w, http.StatusBadRequest, "invalid duration")
			return
		}
		dur = parsed
	}
	rec, err := s.store.ManualBan(req.Target, req.Scope, req.Reason, dur, permanent)
	if err != nil {
		if errors.Is(err, store.ErrAllowlisted) {
			writeError(w, http.StatusConflict, err.Error())
			return
		}
		if errors.Is(err, store.ErrInvalidInput) {
			writeError(w, http.StatusBadRequest, err.Error())
			return
		}
		writeError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rec)
}

func (s *Server) handleUnban(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	defer r.Body.Close()
	var req struct {
		Target        string `json:"target"`
		Scope         string `json:"scope"`
		ResetOffenses bool   `json:"reset_offenses"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeError(w, http.StatusBadRequest, "invalid json")
		return
	}
	removed, err := s.store.Unban(req.Target, req.Scope, req.ResetOffenses)
	if err != nil {
		if errors.Is(err, store.ErrInvalidInput) {
			writeError(w, http.StatusBadRequest, err.Error())
			return
		}
		writeError(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"removed": removed, "seq": s.store.Seq()})
}

func (s *Server) handleAllowlist(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		writeJSON(w, http.StatusOK, s.store.ListAllowlist())
	case http.MethodPost:
		defer r.Body.Close()
		var req struct {
			CIDR string `json:"cidr"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeError(w, http.StatusBadRequest, "invalid json")
			return
		}
		canonical, removed, err := s.store.AddAllowlist(req.CIDR)
		if err != nil {
			if errors.Is(err, store.ErrInvalidInput) {
				writeError(w, http.StatusBadRequest, err.Error())
				return
			}
			writeError(w, http.StatusInternalServerError, err.Error())
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"cidr": canonical, "removed_bans": removed})
	case http.MethodDelete:
		cidr := r.URL.Query().Get("cidr")
		if cidr == "" {
			defer r.Body.Close()
			var req struct {
				CIDR string `json:"cidr"`
			}
			if err := json.NewDecoder(r.Body).Decode(&req); err == nil {
				cidr = req.CIDR
			}
		}
		if err := s.store.DeleteAllowlist(cidr); err != nil {
			switch {
			case errors.Is(err, store.ErrStaticAllowlist):
				writeError(w, http.StatusConflict, err.Error())
			case errors.Is(err, store.ErrNotFound):
				writeError(w, http.StatusNotFound, err.Error())
			case errors.Is(err, store.ErrInvalidInput):
				writeError(w, http.StatusBadRequest, err.Error())
			default:
				writeError(w, http.StatusInternalServerError, err.Error())
			}
			return
		}
		if n, err := ipkey.ParseCIDR(cidr, false); err == nil {
			cidr = n.String()
		}
		writeJSON(w, http.StatusOK, map[string]any{"deleted": cidr})
	default:
		writeError(w, http.StatusMethodNotAllowed, "method not allowed")
	}
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func writeError(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]string{"error": msg})
}
