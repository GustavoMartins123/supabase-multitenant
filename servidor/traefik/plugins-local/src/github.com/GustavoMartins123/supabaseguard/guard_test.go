package supabaseguard

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type mutableClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *mutableClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *mutableClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

func newTestGuard(t *testing.T, next http.Handler, config *Config, clock *mutableClock) *Guard {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	handler, err := New(ctx, next, config, "test")
	if err != nil {
		t.Fatal(err)
	}
	guard := handler.(*Guard)
	guard.now = clock.Now
	guard.hub.now = clock.Now
	if guard.observeHub != nil {
		guard.observeHub.now = clock.Now
	}
	t.Cleanup(guard.Close)
	return guard
}

func request(t *testing.T, handler http.Handler, method string, path string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(method, "http://example.test"+path, nil)
	req.RemoteAddr = "203.0.113.10:40000"
	recorder := httptest.NewRecorder()
	handler.ServeHTTP(recorder, req)
	return recorder
}

func TestProjectProfileNeverCountsSuccess(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	guard := newTestGuard(t, next, config, clock)

	for i := 0; i < 30; i++ {
		response := request(t, guard, http.MethodPost, "/project-a/auth/v1/token")
		if response.Code != http.StatusOK {
			t.Fatalf("request %d returned %d", i, response.Code)
		}
	}
}

func TestProjectProfileNeverCountsServerErrors(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	guard := newTestGuard(t, next, config, clock)

	for i := 0; i < 30; i++ {
		response := request(t, guard, http.MethodPost, "/project-a/auth/v1/token")
		if response.Code != http.StatusInternalServerError {
			t.Fatalf("request %d returned %d", i, response.Code)
		}
	}
}

func TestNormalNotFoundDoesNotCount(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNotFound)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	guard := newTestGuard(t, next, config, clock)

	for i := 0; i < 30; i++ {
		response := request(t, guard, http.MethodGet, "/project-a/rest/v1/missing")
		if response.Code != http.StatusNotFound {
			t.Fatalf("request %d returned %d", i, response.Code)
		}
	}
}

func TestScannerPathBansOnlyAfterConfiguredFailures(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/project-a/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	guard := newTestGuard(t, next, config, clock)

	for i := 0; i < 2; i++ {
		response := request(t, guard, http.MethodGet, "/project-a/.env")
		if response.Code != http.StatusNotFound {
			t.Fatalf("scanner request %d returned %d", i, response.Code)
		}
	}
	blocked := request(t, guard, http.MethodGet, "/project-a/rest/v1/table")
	if blocked.Code != http.StatusTooManyRequests {
		t.Fatalf("expected 429, got %d", blocked.Code)
	}
}

func TestAuthFailuresAreScopedPerProjectInstance(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	failure := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusBadRequest)
	})
	success := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})

	configA := CreateConfig()
	configA.Mode = "enforce"
	configA.Scope = "project-a"
	configA.AuthThreshold = 3
	guardA := newTestGuard(t, failure, configA, clock)

	configB := CreateConfig()
	configB.Mode = "enforce"
	configB.Scope = "project-b"
	configB.AuthThreshold = 3
	guardB := newTestGuard(t, success, configB, clock)

	for i := 0; i < 3; i++ {
		response := request(t, guardA, http.MethodPost, "/project-a/auth/v1/token")
		if response.Code != http.StatusBadRequest {
			t.Fatalf("failure request %d returned %d", i, response.Code)
		}
	}

	blocked := request(t, guardA, http.MethodGet, "/project-a/rest/v1/table")
	if blocked.Code != http.StatusTooManyRequests {
		t.Fatalf("expected project A to be blocked, got %d", blocked.Code)
	}

	allowed := request(t, guardB, http.MethodGet, "/project-b/rest/v1/table")
	if allowed.Code != http.StatusOK {
		t.Fatalf("expected project B to remain allowed, got %d", allowed.Code)
	}
}

func TestBanExpiresWithoutBeingExtendedByBlockedRequests(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/project-a/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	config.ScannerBanTime = "10m"
	guard := newTestGuard(t, next, config, clock)

	request(t, guard, http.MethodGet, "/project-a/.env")
	request(t, guard, http.MethodGet, "/project-a/.env")
	if response := request(t, guard, http.MethodGet, "/project-a/rest/v1/table"); response.Code != http.StatusTooManyRequests {
		t.Fatalf("expected initial ban, got %d", response.Code)
	}

	clock.Advance(9 * time.Minute)
	if response := request(t, guard, http.MethodGet, "/project-a/rest/v1/table"); response.Code != http.StatusTooManyRequests {
		t.Fatalf("expected ban before expiry, got %d", response.Code)
	}

	clock.Advance(2 * time.Minute)
	if response := request(t, guard, http.MethodGet, "/project-a/rest/v1/table"); response.Code != http.StatusOK {
		t.Fatalf("expected ban to expire, got %d", response.Code)
	}
}

func TestObserveModeNeverBlocks(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/project-a/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	config := CreateConfig()
	config.Mode = "observe"
	config.Scope = "project-a"
	guard := newTestGuard(t, next, config, clock)

	request(t, guard, http.MethodGet, "/project-a/.env")
	request(t, guard, http.MethodGet, "/project-a/.env")
	for i := 0; i < 5; i++ {
		response := request(t, guard, http.MethodGet, "/project-a/rest/v1/table")
		if response.Code != http.StatusOK {
			t.Fatalf("observe request %d returned %d", i, response.Code)
		}
	}
}

func TestShardedConcurrentAccessNeverEvictsActiveBans(t *testing.T) {
	now := time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/project-a/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	config.CleanupInterval = "1h"
	guard := newTestGuard(t, next, config, &mutableClock{now: now})

	request(t, guard, http.MethodGet, "/project-a/.env")
	request(t, guard, http.MethodGet, "/project-a/.env")

	var wg sync.WaitGroup
	for worker := 0; worker < 16; worker++ {
		wg.Add(1)
		go func(id int) {
			defer wg.Done()
			for step := 0; step < 50; step++ {
				ip := fmt.Sprintf("198.51.100.%d:%d", (id*50+step)%250+1, 30000+id)
				path := "/project-a/rest/v1/items"
				if step%3 == 0 {
					path = "/project-a/.env"
				}
				req := httptest.NewRequest(http.MethodGet, "http://example.test"+path, nil)
				req.RemoteAddr = ip
				recorder := httptest.NewRecorder()
				guard.ServeHTTP(recorder, req)
			}
		}(worker)
	}
	wg.Wait()

	blocked := request(t, guard, http.MethodGet, "/project-a/rest/v1/items")
	if blocked.Code != http.StatusTooManyRequests {
		t.Fatalf("active ban must never be evicted under concurrent load, got %d", blocked.Code)
	}
}

func TestRightToLeftXFFAndNeverBansTrustedProxy(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	config.TrustedProxyCIDRs = []string{"10.0.0.0/8"}
	guard := newTestGuard(t, next, config, clock)

	for i := 0; i < 3; i++ {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
		req.RemoteAddr = "10.0.0.5:1234"
		req.Header.Set("X-Forwarded-For", "198.51.100.1, 203.0.113.44, 10.0.0.2")
		rec := httptest.NewRecorder()
		guard.ServeHTTP(rec, req)
	}

	reqSpoof := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqSpoof.RemoteAddr = "10.0.0.5:1234"
	reqSpoof.Header.Set("X-Forwarded-For", "198.51.100.1, 203.0.113.44, 10.0.0.2")
	recSpoof := httptest.NewRecorder()
	guard.ServeHTTP(recSpoof, reqSpoof)
	if recSpoof.Code != http.StatusTooManyRequests {
		t.Fatalf("expected rightmost untrusted client 203.0.113.44 banned, got %d", recSpoof.Code)
	}

	reqInnocent := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqInnocent.RemoteAddr = "10.0.0.5:1234"
	reqInnocent.Header.Set("X-Forwarded-For", "198.51.100.1")
	recInnocent := httptest.NewRecorder()
	guard.ServeHTTP(recInnocent, reqInnocent)
	if recInnocent.Code != http.StatusOK {
		t.Fatalf("expected leftmost spoofed IP 198.51.100.1 NOT banned, got %d", recInnocent.Code)
	}

	for i := 0; i < 5; i++ {
		reqNoXFF := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
		reqNoXFF.RemoteAddr = "10.0.0.5:1234"
		recNoXFF := httptest.NewRecorder()
		guard.ServeHTTP(recNoXFF, reqNoXFF)
	}
	reqProxy := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqProxy.RemoteAddr = "10.0.0.5:1234"
	reqProxy.Header.Set("X-Forwarded-For", "192.0.2.99")
	recProxy := httptest.NewRecorder()
	guard.ServeHTTP(recProxy, reqProxy)
	if recProxy.Code != http.StatusOK {
		t.Fatalf("trusted proxy must never be banned, got %d", recProxy.Code)
	}
}

func TestDaemonSyncCrossRoutePermanentBanAndObserveIsolation(t *testing.T) {
	var eventsSeen atomic.Int64
	var mu sync.Mutex
	var epoch = "epoch-1"
	var seq uint64 = 1
	bans := []wireBan{
		{CIDR: "198.51.100.99/32", Scope: "*", Rule: "manual", Source: "manual", ExpiresAtNs: 0, OffenseCount: 1, Seq: 1},
	}

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasPrefix(r.URL.Path, "/v1/sync"):
			mu.Lock()
			curEpoch := epoch
			curSeq := seq
			curBans := append([]wireBan(nil), bans...)
			mu.Unlock()
			if r.URL.Query().Get("epoch") != curEpoch {
				_ = json.NewEncoder(w).Encode(wireSyncResponse{
					Mode:      "snapshot",
					Epoch:     curEpoch,
					Seq:       curSeq,
					Bans:      curBans,
					Allowlist: []string{"192.0.2.1/32"},
				})
				return
			}
			time.Sleep(30 * time.Millisecond)
			_ = json.NewEncoder(w).Encode(wireSyncResponse{Mode: "delta", Epoch: curEpoch, Seq: curSeq})
		case r.URL.Path == "/v1/events":
			var req struct {
				Events []pendingEvent `json:"events"`
			}
			_ = json.NewDecoder(r.Body).Decode(&req)
			eventsSeen.Add(int64(len(req.Events)))
			mu.Lock()
			var upserts []wireBan
			for _, ev := range req.Events {
				seq++
				wb := wireBan{
					CIDR:         ev.IP + "/32",
					Scope:        "*",
					Rule:         ev.Rule,
					Source:       "auto",
					ExpiresAtNs:  time.Now().Add(time.Hour).UnixNano(),
					OffenseCount: 1,
					Seq:          seq,
				}
				bans = append(bans, wb)
				upserts = append(upserts, wb)
			}
			curSeq := seq
			curEpoch := epoch
			mu.Unlock()
			_ = json.NewEncoder(w).Encode(wireEventsResponse{Epoch: curEpoch, Seq: curSeq, Upserts: upserts})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	clock := &mutableClock{now: time.Now()}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})

	cfgA := CreateConfig()
	cfgA.Mode = "enforce"
	cfgA.Scope = "project-a"
	cfgA.DaemonURL = srv.URL
	cfgA.SyncInterval = "25ms"
	guardA := newTestGuard(t, next, cfgA, clock)

	cfgB := CreateConfig()
	cfgB.Mode = "enforce"
	cfgB.Scope = "project-b"
	cfgB.DaemonURL = srv.URL
	cfgB.SyncInterval = "25ms"
	guardB := newTestGuard(t, next, cfgB, clock)

	cfgObs := CreateConfig()
	cfgObs.Mode = "observe"
	cfgObs.Scope = "project-obs"
	cfgObs.DaemonURL = srv.URL
	cfgObs.SyncInterval = "25ms"
	guardObs := newTestGuard(t, next, cfgObs, clock)

	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
		req.RemoteAddr = "198.51.100.99:1234"
		rec := httptest.NewRecorder()
		guardA.ServeHTTP(rec, req)
		if rec.Code == http.StatusForbidden {
			break
		}
		time.Sleep(15 * time.Millisecond)
	}
	reqPerm := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqPerm.RemoteAddr = "198.51.100.99:1234"
	recPerm := httptest.NewRecorder()
	guardB.ServeHTTP(recPerm, reqPerm)
	if recPerm.Code != http.StatusForbidden {
		t.Fatalf("expected permanent manual ban to return 403 across routes, got %d", recPerm.Code)
	}

	reqObs := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
	reqObs.RemoteAddr = "203.0.113.200:1234"
	guardObs.ServeHTTP(httptest.NewRecorder(), reqObs)
	guardObs.ServeHTTP(httptest.NewRecorder(), reqObs)
	time.Sleep(80 * time.Millisecond)
	if eventsSeen.Load() != 0 {
		t.Fatalf("observe mode must NOT send enforcement events to daemon, saw %d", eventsSeen.Load())
	}

	for i := 0; i < 2; i++ {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
		req.RemoteAddr = "203.0.113.201:1234"
		guardA.ServeHTTP(httptest.NewRecorder(), req)
	}
	reqCross := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqCross.RemoteAddr = "203.0.113.201:1234"
	recCross := httptest.NewRecorder()
	guardB.ServeHTTP(recCross, reqCross)
	if recCross.Code != http.StatusTooManyRequests {
		t.Fatalf("expected scanner ban shared across routes via hub, got %d", recCross.Code)
	}

	deadline = time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) && eventsSeen.Load() == 0 {
		time.Sleep(15 * time.Millisecond)
	}
	if eventsSeen.Load() == 0 {
		t.Fatal("expected enforce hit events flushed to daemon")
	}
}

func TestBackgroundCleanupEvictsStaleEntries(t *testing.T) {
	base := time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)
	var currentUnix atomic.Int64
	currentUnix.Store(base.Unix())
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNotFound)
	})
	config := CreateConfig()
	config.Mode = "enforce"
	config.Scope = "project-a"
	config.ScannerThreshold = 5
	config.CleanupInterval = "15ms"
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	handler, err := New(ctx, next, config, "cleanup-test")
	if err != nil {
		t.Fatal(err)
	}
	guard := handler.(*Guard)
	defer guard.Close()
	guard.now = func() time.Time { return time.Unix(currentUnix.Load(), 0).UTC() }
	guard.hub.now = guard.now

	request(t, guard, http.MethodGet, "/project-a/.env")
	if got := atomic.LoadInt64(&guard.hub.trackedHits); got != 1 {
		t.Fatalf("expected 1 tracked client, got %d", got)
	}

	currentUnix.Store(base.Add(3 * time.Hour).Unix())
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		if atomic.LoadInt64(&guard.hub.trackedHits) == 0 {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("expected background cleanup to evict stale entry, remaining=%d", atomic.LoadInt64(&guard.hub.trackedHits))
}

func TestIPv6PrefixBanAndNonPositiveCleanupInterval(t *testing.T) {
	clock := &mutableClock{now: time.Date(2026, 7, 12, 12, 0, 0, 0, time.UTC)}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	cfg := CreateConfig()
	cfg.Mode = "enforce"
	cfg.Scope = "project-a"
	cfg.IPv6BanPrefix = 64
	g := newTestGuard(t, next, cfg, clock)

	for i := 0; i < 2; i++ {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
		req.RemoteAddr = "[2001:db8:1:2::1]:1234"
		g.ServeHTTP(httptest.NewRecorder(), req)
	}
	reqSib := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqSib.RemoteAddr = "[2001:db8:1:2::99]:1234"
	recSib := httptest.NewRecorder()
	g.ServeHTTP(recSib, reqSib)
	if recSib.Code != http.StatusTooManyRequests {
		t.Fatalf("expected sibling in banned /64 blocked, got %d", recSib.Code)
	}

	badCfg := CreateConfig()
	badCfg.Scope = "project-a"
	badCfg.CleanupInterval = "0s"
	if _, err := New(context.Background(), http.NotFoundHandler(), badCfg, "invalid"); err == nil {
		t.Fatal("expected error for zero cleanupInterval")
	}
}

func TestFlushPendingNeverSkipsInitialSnapshotAndRequeuesOnDecodeError(t *testing.T) {
	syncGate := make(chan struct{})
	var firstSyncEpoch atomic.Value
	firstSyncEpoch.Store("")
	var eventAttempts atomic.Int32
	var mu sync.Mutex
	var syncCalls int

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasPrefix(r.URL.Path, "/v1/sync"):
			mu.Lock()
			syncCalls++
			callNum := syncCalls
			mu.Unlock()
			if callNum == 1 {
				<-syncGate
				firstSyncEpoch.Store(r.URL.Query().Get("epoch"))
				_ = json.NewEncoder(w).Encode(wireSyncResponse{
					Mode:  "snapshot",
					Epoch: "epoch-init",
					Seq:   5,
					Bans: []wireBan{{
						CIDR:         "198.51.100.88/32",
						Scope:        "*",
						Rule:         "manual",
						Source:       "manual",
						ExpiresAtNs:  0,
						OffenseCount: 1,
						Seq:          5,
					}},
				})
				return
			}
			time.Sleep(25 * time.Millisecond)
			_ = json.NewEncoder(w).Encode(wireSyncResponse{Mode: "delta", Epoch: "epoch-init", Seq: 5})
		case r.URL.Path == "/v1/events":
			attempt := eventAttempts.Add(1)
			if attempt == 1 {
				w.WriteHeader(http.StatusOK)
				_, _ = w.Write([]byte(`{invalid-json`))
				return
			}
			_ = json.NewEncoder(w).Encode(wireEventsResponse{Epoch: "epoch-init", Seq: 6})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	clock := &mutableClock{now: time.Now()}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	cfg := CreateConfig()
	cfg.Mode = "enforce"
	cfg.Scope = "proj-snap"
	cfg.DaemonURL = srv.URL
	cfg.SyncInterval = "25ms"
	g := newTestGuard(t, next, cfg, clock)

	req := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
	req.RemoteAddr = "203.0.113.15:1234"
	g.ServeHTTP(httptest.NewRecorder(), req)
	g.ServeHTTP(httptest.NewRecorder(), req)

	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) && eventAttempts.Load() < 2 {
		time.Sleep(15 * time.Millisecond)
	}
	if eventAttempts.Load() < 2 {
		t.Fatalf("expected decode error to requeue batch and retry, attempts=%d", eventAttempts.Load())
	}

	g.hub.mu.Lock()
	curEpoch := g.hub.epoch
	curSeq := g.hub.seq
	g.hub.mu.Unlock()
	if curEpoch != "" || curSeq != 0 {
		t.Fatalf("flushPending must not advance sync cursor before snapshot, got epoch=%q seq=%d", curEpoch, curSeq)
	}

	close(syncGate)
	deadline = time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		reqCheck := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
		reqCheck.RemoteAddr = "198.51.100.88:1234"
		rec := httptest.NewRecorder()
		g.ServeHTTP(rec, reqCheck)
		if rec.Code == http.StatusForbidden {
			if got := firstSyncEpoch.Load().(string); got != "" {
				t.Fatalf("expected first sync with empty epoch, got %q", got)
			}
			return
		}
		time.Sleep(15 * time.Millisecond)
	}
	t.Fatal("expected initial persistent ban from snapshot to block 198.51.100.88")
}

func TestDynamicAllowlistSyncAndSkippedOptimisticBanReconciled(t *testing.T) {
	var sendAllowDelta atomic.Bool
	var deltaSent atomic.Bool
	var batchGateMu sync.Mutex
	batch1Started := make(chan struct{})
	batch1Release := make(chan struct{})
	var eventsCall atomic.Int32

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasPrefix(r.URL.Path, "/v1/sync"):
			if r.URL.Query().Get("epoch") == "" {
				_ = json.NewEncoder(w).Encode(wireSyncResponse{
					Mode:  "snapshot",
					Epoch: "ep-allow",
					Seq:   1,
				})
				return
			}
			if sendAllowDelta.Load() && deltaSent.CompareAndSwap(false, true) {
				_ = json.NewEncoder(w).Encode(wireSyncResponse{
					Mode:             "delta",
					Epoch:            "ep-allow",
					Seq:              2,
					AllowlistUpdated: true,
					Allowlist:        []string{"192.0.2.77/32"},
				})
				return
			}
			time.Sleep(25 * time.Millisecond)
			_ = json.NewEncoder(w).Encode(wireSyncResponse{Mode: "delta", Epoch: "ep-allow", Seq: 2})
		case r.URL.Path == "/v1/events":
			var req struct {
				Events []pendingEvent `json:"events"`
			}
			_ = json.NewDecoder(r.Body).Decode(&req)
			n := eventsCall.Add(1)
			if n == 1 {
				batchGateMu.Lock()
				select {
				case <-batch1Started:
				default:
					close(batch1Started)
				}
				batchGateMu.Unlock()
				<-batch1Release
				_ = json.NewEncoder(w).Encode(wireEventsResponse{Epoch: "ep-allow", Seq: 3})
				return
			}
			var skipped []wireSkippedEvent
			for _, ev := range req.Events {
				if ev.IP == "192.0.2.88" {
					skipped = append(skipped, wireSkippedEvent{
						IP:     ev.IP,
						CIDR:   "192.0.2.88/32",
						Scope:  "*",
						Reason: "allowlisted",
					})
				}
			}
			_ = json.NewEncoder(w).Encode(wireEventsResponse{Epoch: "ep-allow", Seq: 4, Skipped: skipped})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	clock := &mutableClock{now: time.Now()}
	next := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/.env" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	cfg := CreateConfig()
	cfg.Mode = "enforce"
	cfg.Scope = "proj-allow"
	cfg.DaemonURL = srv.URL
	cfg.SyncInterval = "25ms"
	g := newTestGuard(t, next, cfg, clock)

	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		g.hub.mu.Lock()
		ep := g.hub.epoch
		g.hub.mu.Unlock()
		if ep == "ep-allow" {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}

	req1 := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
	req1.RemoteAddr = "198.51.100.55:1234"
	g.ServeHTTP(httptest.NewRecorder(), req1)
	<-batch1Started

	req2 := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
	req2.RemoteAddr = "198.51.100.55:1234"
	g.ServeHTTP(httptest.NewRecorder(), req2)
	close(batch1Release)

	time.Sleep(60 * time.Millisecond)
	g.hub.mu.Lock()
	bEntry, ok := g.hub.bans[banKey("198.51.100.55/32", "*")]
	g.hub.mu.Unlock()
	if !ok {
		t.Fatal("expected optimistic ban for 198.51.100.55/32")
	}
	if bEntry.localPending && bEntry.localBatch == 1 {
		t.Fatal("batch 1 must not claim optimistic ban created while batch 1 was in flight")
	}

	sendAllowDelta.Store(true)
	deadline = time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) && !deltaSent.Load() {
		time.Sleep(10 * time.Millisecond)
	}
	time.Sleep(60 * time.Millisecond)
	for i := 0; i < 2; i++ {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
		req.RemoteAddr = "192.0.2.77:1234"
		g.ServeHTTP(httptest.NewRecorder(), req)
	}
	reqOk := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
	reqOk.RemoteAddr = "192.0.2.77:1234"
	recOk := httptest.NewRecorder()
	g.ServeHTTP(recOk, reqOk)
	if recOk.Code != http.StatusOK {
		t.Fatalf("expected dynamically allowlisted IP not banned, got %d", recOk.Code)
	}

	for i := 0; i < 2; i++ {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/.env", nil)
		req.RemoteAddr = "192.0.2.88:1234"
		g.ServeHTTP(httptest.NewRecorder(), req)
	}
	deadline = time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		reqSkip := httptest.NewRequest(http.MethodGet, "http://example.test/ok", nil)
		reqSkip.RemoteAddr = "192.0.2.88:1234"
		recSkip := httptest.NewRecorder()
		g.ServeHTTP(recSkip, reqSkip)
		if recSkip.Code == http.StatusOK {
			return
		}
		time.Sleep(15 * time.Millisecond)
	}
	t.Fatal("expected optimistic local ban for daemon-skipped allowlisted IP to be removed")
}

func TestUnusedGuardReleasesHubOnContextCancel(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		time.Sleep(25 * time.Millisecond)
		_ = json.NewEncoder(w).Encode(wireSyncResponse{Mode: "snapshot", Epoch: "ep-unused", Seq: 1})
	}))
	defer srv.Close()

	endpoint := "http:" + strings.TrimRight(srv.URL, "/")
	ctx, cancel := context.WithCancel(context.Background())
	cfg := CreateConfig()
	cfg.Mode = "enforce"
	cfg.Scope = "proj-unused"
	cfg.DaemonURL = srv.URL
	cfg.SyncInterval = "25ms"
	if _, err := New(ctx, http.NotFoundHandler(), cfg, "unused"); err != nil {
		t.Fatal(err)
	}
	hubRegistryMu.Lock()
	_, exists := hubRegistry[endpoint]
	hubRegistryMu.Unlock()
	if !exists {
		t.Fatal("expected hub registered after New()")
	}

	cancel()
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		hubRegistryMu.Lock()
		_, still := hubRegistry[endpoint]
		hubRegistryMu.Unlock()
		if !still {
			return
		}
		time.Sleep(15 * time.Millisecond)
	}
	t.Fatal("expected unused middleware context cancel to release hub from registry")
}
