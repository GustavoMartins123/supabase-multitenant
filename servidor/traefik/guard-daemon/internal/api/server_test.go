package api

import (
	"bytes"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/GustavoMartins123/guard-daemon/internal/store"
)

func TestAPIAuthAllowlistAndMetrics(t *testing.T) {
	_, staticNet, _ := net.ParseCIDR("192.0.2.0/24")
	st, err := store.New(store.Config{StaticAllowlist: []*net.IPNet{staticNet}})
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()

	token := strings.Repeat("a", 64)
	h := NewHandler(st, token)

	req := httptest.NewRequest(http.MethodGet, "/healthz", nil)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("expected healthz open, got %d", rec.Code)
	}

	req = httptest.NewRequest(http.MethodGet, "/v1/bans", nil)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("expected 401 without token, got %d", rec.Code)
	}

	banBody, _ := json.Marshal(map[string]string{"target": "203.0.113.9", "scope": "*", "duration": "permanent", "reason": "manual"})
	req = httptest.NewRequest(http.MethodPost, "/v1/ban", bytes.NewReader(banBody))
	req.Header.Set("Authorization", "Bearer "+token)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200 on manual ban, got %d: %s", rec.Code, rec.Body.String())
	}

	req = httptest.NewRequest(http.MethodGet, "/v1/bans", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200 on list bans, got %d", rec.Code)
	}
	var listResp struct {
		Bans []store.BanRecord `json:"bans"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &listResp); err != nil || len(listResp.Bans) != 1 || listResp.Bans[0].ExpiresAtNs != 0 {
		t.Fatalf("unexpected bans payload: %s err=%v", rec.Body.String(), err)
	}

	delBody, _ := json.Marshal(map[string]string{"cidr": "192.0.2.0/24"})
	req = httptest.NewRequest(http.MethodDelete, "/v1/allowlist", bytes.NewReader(delBody))
	req.Header.Set("Authorization", "Bearer "+token)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusConflict {
		t.Fatalf("expected 409 deleting static allowlist, got %d", rec.Code)
	}

	banAllowBody, _ := json.Marshal(map[string]string{"target": "192.0.2.77", "scope": "*", "duration": "1h", "reason": "allowlisted"})
	req = httptest.NewRequest(http.MethodPost, "/v1/ban", bytes.NewReader(banAllowBody))
	req.Header.Set("Authorization", "Bearer "+token)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusConflict {
		t.Fatalf("expected 409 banning allowlisted target, got %d: %s", rec.Code, rec.Body.String())
	}

	evBody, _ := json.Marshal(map[string]any{
		"batch_id": "b1",
		"events": []map[string]any{{
			"ip": "192.0.2.77", "scope": "*", "rule": "scanner-path", "count": 2, "threshold": 2,
		}},
	})
	req = httptest.NewRequest(http.MethodPost, "/v1/events", bytes.NewReader(evBody))
	req.Header.Set("Authorization", "Bearer "+token)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	var evResp struct {
		Skipped []store.SkippedEvent `json:"skipped"`
	}
	if rec.Code != http.StatusOK || json.Unmarshal(rec.Body.Bytes(), &evResp) != nil || len(evResp.Skipped) != 1 || evResp.Skipped[0].Reason != "allowlisted" {
		t.Fatalf("expected allowlisted skipped event, got code=%d body=%s", rec.Code, rec.Body.String())
	}

	req = httptest.NewRequest(http.MethodGet, "/metrics", nil)
	req.Header.Set("Authorization", "Bearer "+token)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "guard_active_bans 1") || !strings.Contains(rec.Body.String(), "guard_epoch{epoch=") {
		t.Fatalf("unexpected metrics: code=%d body=%s", rec.Code, rec.Body.String())
	}
}
