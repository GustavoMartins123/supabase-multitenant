package geoblock

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type testClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *testClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *testClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

func newMiddleware(t *testing.T, cfg *Config, clock *testClock) *GeoBlock {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	next := http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	h, err := New(ctx, next, cfg, "geo-test")
	if err != nil {
		t.Fatal(err)
	}
	g := h.(*GeoBlock)
	if clock != nil {
		g.now = clock.Now
	}
	t.Cleanup(g.Close)
	return g
}

func TestConfigValidation(t *testing.T) {
	cases := []struct {
		name string
		edit func(*Config)
	}{
		{"missing api", func(c *Config) { c.API = "" }},
		{"missing placeholder", func(c *Config) { c.API = "http://geoip/v1" }},
		{"non-http scheme", func(c *Config) { c.API = "file:///tmp/{ip}" }},
		{"bad country", func(c *Config) { c.Countries = []string{"BRA"} }},
		{"unrestricted proxy", func(c *Config) { c.TrustedProxyCIDRs = []string{"0.0.0.0/0"} }},
		{"mapped proxy", func(c *Config) { c.TrustedProxyCIDRs = []string{"::ffff:10.0.0.0/104"} }},
		{"bad error status", func(c *Config) { c.ErrorStatusCode = 200 }},
		{"zero sweep interval", func(c *Config) { c.SweepInterval = "0s" }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			cfg := CreateConfig()
			cfg.API = "http://127.0.0.1:8000/v1/ip/country/{ip}"
			cfg.Countries = []string{"BR"}
			tc.edit(cfg)
			if _, err := New(context.Background(), http.NotFoundHandler(), cfg, "bad"); err == nil {
				t.Fatalf("expected error for %s", tc.name)
			}
		})
	}
}

func TestCountryAllowBlockUnknownNegativeCacheAndRecovery(t *testing.T) {
	var hits atomic.Int64
	var mode atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		switch {
		case strings.HasSuffix(r.URL.Path, "/203.0.113.10"):
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte("BR"))
		case strings.HasSuffix(r.URL.Path, "/203.0.113.20"):
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte("US"))
		case strings.HasSuffix(r.URL.Path, "/203.0.113.30"):
			w.WriteHeader(http.StatusNotFound)
			_, _ = w.Write([]byte(strings.Repeat("x", 4096)))
		case strings.HasSuffix(r.URL.Path, "/203.0.113.40"):
			if mode.Load() == 0 {
				w.WriteHeader(http.StatusServiceUnavailable)
				_, _ = w.Write([]byte("down"))
				return
			}
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte("BR"))
		case strings.HasSuffix(r.URL.Path, "/203.0.113.50"):
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte("INVALID_LONG_BODY"))
		}
	}))
	defer srv.Close()

	clock := &testClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	cfg := CreateConfig()
	cfg.API = srv.URL + "/v1/ip/country/{ip}"
	cfg.Countries = []string{"BR"}
	cfg.PositiveTTL = "1h"
	cfg.NegativeTTL = "30s"
	cfg.ErrorTTL = "5s"
	g := newMiddleware(t, cfg, clock)

	call := func(ip string) int {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
		if strings.Contains(ip, ":") {
			req.RemoteAddr = "[" + ip + "]:1234"
		} else {
			req.RemoteAddr = ip + ":1234"
		}
		rec := httptest.NewRecorder()
		g.ServeHTTP(rec, req)
		return rec.Code
	}

	if code := call("203.0.113.10"); code != http.StatusOK {
		t.Fatalf("expected BR allowed, got %d", code)
	}
	if code := call("::ffff:203.0.113.10"); code != http.StatusOK {
		t.Fatalf("expected mapped IPv4 cache hit allowed, got %d", code)
	}
	if hits.Load() != 1 {
		t.Fatalf("expected mapped IPv4 to reuse cache, got %d upstream hits", hits.Load())
	}

	if code := call("203.0.113.20"); code != http.StatusForbidden {
		t.Fatalf("expected US blocked, got %d", code)
	}

	before := hits.Load()
	if code := call("203.0.113.30"); code != http.StatusForbidden {
		t.Fatalf("expected 404 unknown blocked, got %d", code)
	}
	if code := call("203.0.113.30"); code != http.StatusForbidden {
		t.Fatalf("expected cached 404 unknown blocked, got %d", code)
	}
	if got := hits.Load() - before; got != 1 {
		t.Fatalf("expected negative cache to coalesce 404s, got %d hits", got)
	}

	before = hits.Load()
	if code := call("203.0.113.40"); code != http.StatusServiceUnavailable {
		t.Fatalf("expected 503 on backend error, got %d", code)
	}
	if code := call("203.0.113.40"); code != http.StatusServiceUnavailable {
		t.Fatalf("expected cached 503 on backend error, got %d", code)
	}
	if got := hits.Load() - before; got != 1 {
		t.Fatalf("expected errorTTL cache to absorb burst, got %d hits", got)
	}

	mode.Store(1)
	clock.Advance(6 * time.Second)
	if code := call("203.0.113.40"); code != http.StatusOK {
		t.Fatalf("expected recovery after errorTTL, got %d", code)
	}

	if code := call("203.0.113.50"); code != http.StatusServiceUnavailable {
		t.Fatalf("expected malformed 200 to return 503, got %d", code)
	}
}

func TestKeepAliveConnectionReusedAcross404Responses(t *testing.T) {
	var newConns atomic.Int64
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNotFound)
		_, _ = w.Write([]byte(strings.Repeat("a", 8192)))
	}))
	srv.Config.ConnState = func(_ net.Conn, state http.ConnState) {
		if state == http.StateNew {
			newConns.Add(1)
		}
	}
	srv.Start()
	defer srv.Close()

	cfg := CreateConfig()
	cfg.API = srv.URL + "/v1/ip/country/{ip}"
	cfg.Countries = []string{"BR"}
	g := newMiddleware(t, cfg, nil)

	for i := 0; i < 20; i++ {
		req := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
		req.RemoteAddr = fmt.Sprintf("198.51.100.%d:4567", i+1)
		rec := httptest.NewRecorder()
		g.ServeHTTP(rec, req)
		if rec.Code != http.StatusForbidden {
			t.Fatalf("request %d expected 403, got %d", i, rec.Code)
		}
	}
	if newConns.Load() != 1 {
		t.Fatalf("expected single keep-alive connection across drained 404s, got %d", newConns.Load())
	}
}

func TestRightToLeftXFFAndSpoofResistance(t *testing.T) {
	var seen []string
	var mu sync.Mutex
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ip := strings.TrimPrefix(r.URL.Path, "/v1/ip/country/")
		mu.Lock()
		seen = append(seen, ip)
		mu.Unlock()
		if ip == "203.0.113.7" {
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte("BR"))
			return
		}
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("US"))
	}))
	defer srv.Close()

	cfg := CreateConfig()
	cfg.API = srv.URL + "/v1/ip/country/{ip}"
	cfg.Countries = []string{"BR"}
	cfg.TrustedProxyCIDRs = []string{"10.0.0.0/8", "172.16.0.0/12"}
	cfg.AllowLocalRequests = true
	g := newMiddleware(t, cfg, nil)

	req := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req.RemoteAddr = "203.0.113.99:9000"
	req.Header.Set("X-Forwarded-For", "203.0.113.7")
	req.Header.Set("X-Real-IP", "203.0.113.7")
	rec := httptest.NewRecorder()
	g.ServeHTTP(rec, req)
	if rec.Code != http.StatusForbidden {
		t.Fatalf("untrusted peer spoofing XFF/X-Real-IP must fail, got %d", rec.Code)
	}

	req2 := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req2.RemoteAddr = "10.0.0.1:1234"
	hops := make([]string, 0, 40)
	hops = append(hops, "203.0.113.7")
	for i := 0; i < 39; i++ {
		hops = append(hops, fmt.Sprintf("10.0.1.%d", i+1))
	}
	req2.Header.Add("X-Forwarded-For", "198.51.100.5, "+strings.Join(hops[:20], ", "))
	req2.Header.Add("X-Forwarded-For", strings.Join(hops[20:], ", "))
	rec2 := httptest.NewRecorder()
	g.ServeHTTP(rec2, req2)
	if rec2.Code != http.StatusOK {
		t.Fatalf("expected BR resolved past 39 trusted hops across headers, got %d", rec2.Code)
	}

	req3 := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req3.RemoteAddr = "10.0.0.2:1234"
	req3.Header.Set("X-Forwarded-For", "203.0.113.7, 198.51.100.8, 10.0.0.3")
	rec3 := httptest.NewRecorder()
	g.ServeHTTP(rec3, req3)
	if rec3.Code != http.StatusForbidden {
		t.Fatalf("expected spoofed leftmost IP to be ignored in favor of 198.51.100.8, got %d", rec3.Code)
	}

	req4 := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req4.RemoteAddr = "10.0.0.4:1234"
	rec4 := httptest.NewRecorder()
	g.ServeHTTP(rec4, req4)
	if rec4.Code != http.StatusOK {
		t.Fatalf("expected local trusted peer allowed when allowLocalRequests=true, got %d", rec4.Code)
	}

	cfgPublicProxy := CreateConfig()
	cfgPublicProxy.API = srv.URL + "/v1/ip/country/{ip}"
	cfgPublicProxy.Countries = []string{"BR"}
	cfgPublicProxy.TrustedProxyCIDRs = []string{"198.51.100.0/24"}
	cfgPublicProxy.AllowLocalRequests = true
	gPub := newMiddleware(t, cfgPublicProxy, nil)
	req5 := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req5.RemoteAddr = "198.51.100.10:1234"
	rec5 := httptest.NewRecorder()
	gPub.ServeHTTP(rec5, req5)
	if rec5.Code != http.StatusForbidden {
		t.Fatalf("expected public trusted proxy with no XFF to fail closed, got %d", rec5.Code)
	}

	mu.Lock()
	defer mu.Unlock()
	if len(seen) != 3 || seen[0] != "203.0.113.99" || seen[1] != "203.0.113.7" || seen[2] != "198.51.100.8" {
		t.Fatalf("unexpected resolved IPs: %v", seen)
	}
}

func TestSingleflightCoalescesConcurrentLookups(t *testing.T) {
	var hits atomic.Int64
	gate := make(chan struct{})
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		hits.Add(1)
		<-gate
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("BR"))
	}))
	defer srv.Close()

	cfg := CreateConfig()
	cfg.API = srv.URL + "/v1/ip/country/{ip}"
	cfg.Countries = []string{"BR"}
	g := newMiddleware(t, cfg, nil)

	var wg sync.WaitGroup
	codes := make([]int, 20)
	for i := 0; i < 20; i++ {
		wg.Add(1)
		go func(idx int) {
			defer wg.Done()
			req := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
			req.RemoteAddr = "203.0.113.88:5000"
			rec := httptest.NewRecorder()
			g.ServeHTTP(rec, req)
			codes[idx] = rec.Code
		}(i)
	}
	time.Sleep(40 * time.Millisecond)
	close(gate)
	wg.Wait()

	if hits.Load() != 1 {
		t.Fatalf("expected singleflight to coalesce 20 lookups to 1, got %d", hits.Load())
	}
	for i := 0; i < len(codes); i++ {
		if codes[i] != http.StatusOK {
			t.Fatalf("goroutine %d got status %d", i, codes[i])
		}
	}
}

func TestSweeperRemovesExpiredEntries(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("BR"))
	}))
	defer srv.Close()

	clock := &testClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	cfg := CreateConfig()
	cfg.API = srv.URL + "/v1/ip/country/{ip}"
	cfg.Countries = []string{"BR"}
	cfg.PositiveTTL = "10ms"
	cfg.SweepInterval = "15ms"
	g := newMiddleware(t, cfg, clock)

	req := httptest.NewRequest(http.MethodGet, "http://example.test/", nil)
	req.RemoteAddr = "203.0.113.77:5000"
	rec := httptest.NewRecorder()
	g.ServeHTTP(rec, req)

	count := func() int {
		total := 0
		for i := 0; i < cacheShardCount; i++ {
			g.shards[i].mu.RLock()
			total += len(g.shards[i].entries)
			g.shards[i].mu.RUnlock()
		}
		return total
	}
	if count() != 1 {
		t.Fatalf("expected 1 cached entry, got %d", count())
	}
	clock.Advance(time.Second)
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		if count() == 0 {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("expected sweeper to remove expired entry, remaining=%d", count())
}

func TestSweepLogStateAndJSONEscaping(t *testing.T) {
	clock := &testClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	cfg := CreateConfig()
	cfg.API = "http://127.0.0.1:8000/v1/ip/country/{ip}"
	cfg.Countries = []string{"BR"}
	cfg.LogBlocked = true
	g := newMiddleware(t, cfg, clock)

	g.emitLog("blocked_country", "203.0.113.1")
	clock.Advance(2 * time.Minute)
	g.emitLog("blocked_country", "203.0.113.2")

	g.logMu.Lock()
	beforeSweep := len(g.logState)
	g.logMu.Unlock()
	if beforeSweep != 2 {
		t.Fatalf("expected emitLog not to scan/delete stale entries inline, got %d", beforeSweep)
	}

	g.sweep(clock.Now())
	g.logMu.Lock()
	afterSweep := len(g.logState)
	g.logMu.Unlock()
	if afterSweep != 1 {
		t.Fatalf("expected sweep to remove only expired log window, got %d", afterSweep)
	}

	raw, err := json.Marshal(geoLogPayload{
		Level:    "info",
		Plugin:   "geoblock",
		Name:     "geo\x00test",
		Action:   "blocked",
		ClientIP: "203.0.113.1",
	})
	if err != nil || !json.Valid(raw) {
		t.Fatalf("expected strict RFC 8259 json, got %s err=%v", string(raw), err)
	}
}
