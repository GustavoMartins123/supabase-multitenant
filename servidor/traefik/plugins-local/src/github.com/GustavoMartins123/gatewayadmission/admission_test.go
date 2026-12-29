package gatewayadmission

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

type roundTrip func(*http.Request) (*http.Response, error)

func (f roundTrip) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func middleware(t *testing.T, next http.Handler) *Middleware {
	t.Helper()
	h, err := New(context.Background(), next, &Config{EvaluatorURL: "http://key-authorizer:18010/v1/admit",
		Secret: strings.Repeat("a", 64), TrustedProxyCIDRs: []string{"10.0.0.1/32"}}, "test")
	if err != nil {
		t.Fatal(err)
	}
	return h.(*Middleware)
}

func TestPreflightNeverReachesEvaluatorOrUpstream(t *testing.T) {
	m := middleware(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Fatal("preflight reached upstream")
	}))
	m.client.Transport = roundTrip(func(r *http.Request) (*http.Response, error) {
		t.Fatal("preflight reached the admission evaluator")
		return nil, nil
	})
	r := httptest.NewRequest("OPTIONS", "/abc/rest/v1/items", nil)
	r.RemoteAddr = "198.51.100.7:4321"
	r.Header.Set("Access-Control-Request-Method", "POST")
	w := httptest.NewRecorder()
	m.ServeHTTP(w, r)
	if w.Code != 204 || w.Header().Get("Access-Control-Allow-Origin") != "*" ||
		!strings.Contains(w.Header().Get("Access-Control-Allow-Methods"), "POST") ||
		w.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("unexpected preflight response: %d %v", w.Code, w.Header())
	}
	allowHeaders := make(map[string]bool)
	for _, h := range strings.Split(w.Header().Get("Access-Control-Allow-Headers"), ",") {
		allowHeaders[strings.ToLower(strings.TrimSpace(h))] = true
	}
	for _, required := range []string{
		"Authorization", "Content-Type", "apikey", "X-Client-Info", "X-Supabase-Auth",
		"x-supabase-api-version", "Prefer", "Range", "Content-Profile", "Accept-Profile",
		"Tus-Resumable", "Tus-Version", "Tus-Max-Size", "Tus-Extension",
		"Upload-Length", "Upload-Metadata", "Upload-Offset", "Upload-Concat",
		"Upload-Defer-Length", "x-upsert", "X-Requested-With",
		"x-amz-date", "x-amz-content-sha256", "x-amz-security-token",
		"x-amz-target", "x-amz-user-agent",
	} {
		if !allowHeaders[strings.ToLower(required)] {
			t.Fatalf("missing required preflight header %q in %q", required, w.Header().Get("Access-Control-Allow-Headers"))
		}
	}

	r = httptest.NewRequest("OPTIONS", "/abc/rest/v1/items", nil)
	r.RemoteAddr = "10.0.0.1:12"
	w = httptest.NewRecorder()
	m.ServeHTTP(w, r)
	if w.Code != 403 {
		t.Fatalf("preflight skipped the proxy chain validation: %d", w.Code)
	}
}

func TestEvaluatorTransportReusesConnections(t *testing.T) {
	m := middleware(t, http.NotFoundHandler())
	transport, ok := m.client.Transport.(*http.Transport)
	if !ok || transport != evaluatorTransport {
		t.Fatal("middleware must use the shared evaluator transport")
	}
	if transport.MaxIdleConnsPerHost < 64 || transport.MaxIdleConns < transport.MaxIdleConnsPerHost {
		t.Fatalf("idle pool too small: %d/%d", transport.MaxIdleConnsPerHost, transport.MaxIdleConns)
	}
	if transport.IdleConnTimeout < 60*time.Second || transport.IdleConnTimeout >= 75*time.Second {
		t.Fatalf("idle timeout must stay between 60s and the evaluator keep-alive: %s", transport.IdleConnTimeout)
	}
	if transport.Proxy != nil {
		t.Fatal("evaluator traffic must not follow environment proxies")
	}
}

func TestInvalidProxyNetworks(t *testing.T) {
	for _, value := range []string{"0.0.0.0/0", "::/0", "::ffff:0:0/96", "::ffff:192.0.2.0/120", "192.0.2.1/24", ""} {
		_, err := New(context.Background(), http.NotFoundHandler(), &Config{
			EvaluatorURL: "http://key-authorizer:18010/v1/admit",
			Secret:       strings.Repeat("a", 64), TrustedProxyCIDRs: []string{value}}, "test")
		if err == nil {
			t.Fatalf("invalid proxy network accepted: %q", value)
		}
	}
}

func TestProxyChain(t *testing.T) {
	m := middleware(t, http.NotFoundHandler())
	longTrusted := make([]string, 40)
	for i := range longTrusted {
		longTrusted[i] = "10.0.0.1"
	}
	for _, tc := range []struct {
		peer    string
		headers []string
		want    string
		invalid bool
	}{
		{"10.0.0.2:12", []string{"8.8.8.8"}, "10.0.0.2", false},
		{"10.0.0.1:12", []string{"8.8.8.8"}, "8.8.8.8", false},
		{"10.0.0.1:12", []string{"8.8.8.8, 200.160.2.3"}, "200.160.2.3", false},
		{"10.0.0.1:12", []string{"8.8.8.8", "200.160.2.3, 10.0.0.1"}, "200.160.2.3", false},
		{"10.0.0.1:12", []string{"203.0.113.9, 10.0.0.1", "10.0.0.1"}, "203.0.113.9", false},
		{"10.0.0.1:12", []string{"198.51.100.7, " + strings.Join(longTrusted, ", ")}, "198.51.100.7", false},
		{"10.0.0.1:12", []string{}, "", true},
		{"10.0.0.1:12", []string{""}, "", true},
		{"10.0.0.1:12", []string{"8.8.8.8", ""}, "", true},
		{"10.0.0.1:12", []string{"bad, 8.8.8.8"}, "", true},
		{"10.0.0.1:12", []string{"bad", "200.160.2.3"}, "", true},
		{"10.0.0.1:12", []string{"::ffff:8.8.8.8"}, "8.8.8.8", false},
	} {
		r := httptest.NewRequest("GET", "/", nil)
		r.RemoteAddr = tc.peer
		for _, value := range tc.headers {
			r.Header.Add("X-Forwarded-For", value)
		}
		got, err := m.clientIP(r)
		if (err != nil) != tc.invalid || got != tc.want {
			t.Fatalf("%+v: %q %v", tc, got, err)
		}
	}
}

func TestScrubbingAndStatus(t *testing.T) {
	called := false
	m := middleware(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		called = true
		if r.Header.Get("X-Gateway-Admission") != strings.Repeat("b", 43) ||
			r.Header.Get("X-Country-Code") != "" ||
			r.Header.Get("X-Opaque-Key-Id") != "" ||
			r.Header.Get("X-Edge-Gateway-Token") != "" {
			t.Fatal("unsafe identity headers")
		}
		w.WriteHeader(200)
	}))
	m.client.Transport = roundTrip(func(r *http.Request) (*http.Response, error) {
		var body map[string]string
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatal(err)
		}
		if body["client_ip"] != "200.160.2.3" || body["uri"] != "/abc?q=1" {
			t.Fatal("metadata mismatch")
		}
		return &http.Response{StatusCode: 204, Header: http.Header{"X-Gateway-Admission": {strings.Repeat("b", 43)}}, Body: io.NopCloser(strings.NewReader(""))}, nil
	})
	r := httptest.NewRequest("POST", "/abc?q=1", nil)
	r.RemoteAddr = "10.0.0.1:12"
	r.Header.Set("X-Forwarded-For", "8.8.8.8, 200.160.2.3")
	for _, h := range []string{"X-Gateway-Admission", "X-Country-Code", "X-Opaque-Key-Id", "X-Edge-Gateway-Token"} {
		r.Header.Set(h, "forged")
	}
	w := httptest.NewRecorder()
	m.ServeHTTP(w, r)
	if !called || w.Code != 200 {
		t.Fatal(w.Code)
	}
	called = false
	m.client.Transport = roundTrip(func(r *http.Request) (*http.Response, error) {
		return &http.Response{StatusCode: 429, Header: http.Header{"Retry-After": {"60"}}, Body: io.NopCloser(strings.NewReader(`{"error":"quota","message":"exhausted"}`))}, nil
	})
	w = httptest.NewRecorder()
	m.ServeHTTP(w, r)
	if called || w.Code != 429 || w.Header().Get("Retry-After") != "60" {
		t.Fatal("quota status lost")
	}
	m.client.Transport = roundTrip(func(r *http.Request) (*http.Response, error) {
		return &http.Response{StatusCode: 429, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(`{}`))}, nil
	})
	w = httptest.NewRecorder()
	m.ServeHTTP(w, r)
	if called || w.Code != 503 {
		t.Fatal("invalid protocol accepted")
	}
}
