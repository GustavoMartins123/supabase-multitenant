package geoblock

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"
)

const (
	cacheShardCount = 64
	ipPlaceholder   = "{ip}"
)

type Config struct {
	API                   string   `yaml:"api,omitempty"`
	APITimeoutMs          int      `yaml:"apiTimeoutMs,omitempty"`
	Countries             []string `yaml:"countries,omitempty"`
	AllowLocalRequests    bool     `yaml:"allowLocalRequests,omitempty"`
	AllowUnknownCountries bool     `yaml:"allowUnknownCountries,omitempty"`
	TrustedProxyCIDRs     []string `yaml:"trustedProxyCIDRs,omitempty"`
	Allowlist             []string `yaml:"allowlist,omitempty"`
	PositiveTTL           string   `yaml:"positiveTTL,omitempty"`
	NegativeTTL           string   `yaml:"negativeTTL,omitempty"`
	ErrorTTL              string   `yaml:"errorTTL,omitempty"`
	SweepInterval         string   `yaml:"sweepInterval,omitempty"`
	ErrorStatusCode       int      `yaml:"errorStatusCode,omitempty"`
	LogBlocked            bool     `yaml:"logBlocked,omitempty"`
	SilentStartUp         bool     `yaml:"silentStartUp,omitempty"`
}

func CreateConfig() *Config {
	return &Config{
		APITimeoutMs:          1000,
		AllowLocalRequests:    true,
		AllowUnknownCountries: false,
		PositiveTTL:           "24h",
		NegativeTTL:           "60s",
		ErrorTTL:              "5s",
		SweepInterval:         "1m",
		ErrorStatusCode:       http.StatusServiceUnavailable,
	}
}

var sharedDialer = &net.Dialer{
	Timeout:   5 * time.Second,
	KeepAlive: 30 * time.Second,
}

var sharedTransport = &http.Transport{
	MaxIdleConns:        256,
	MaxIdleConnsPerHost: 256,
	MaxConnsPerHost:     0,
	IdleConnTimeout:     90 * time.Second,
	DisableKeepAlives:   false,
	DialContext: func(ctx context.Context, network string, addr string) (net.Conn, error) {
		return sharedDialer.DialContext(ctx, network, addr)
	},
}

type entryKind uint8

const (
	entryKindCountry entryKind = iota + 1
	entryKindUnknown
	entryKindError
	entryKindCanceled
)

type cacheEntry struct {
	kind      entryKind
	country   string
	expiresAt time.Time
}

type inflightCall struct {
	done chan struct{}
	res  cacheEntry
}

type cacheShard struct {
	mu       sync.RWMutex
	entries  map[[16]byte]cacheEntry
	inflight map[[16]byte]*inflightCall
}

type logWindow struct {
	lastAt     time.Time
	suppressed int
}

type GeoBlock struct {
	next                  http.Handler
	name                  string
	apiPrefix             string
	apiSuffix             string
	apiTimeout            time.Duration
	client                *http.Client
	countries             map[string]struct{}
	allowLocalRequests    bool
	allowUnknownCountries bool
	trustedProxyCIDRs     []*net.IPNet
	allowlist             []*net.IPNet
	positiveTTL           time.Duration
	negativeTTL           time.Duration
	errorTTL              time.Duration
	sweepInterval         time.Duration
	errorStatusCode       int
	logBlocked            bool
	shards                [cacheShardCount]cacheShard
	ctx                   context.Context
	stopCh                chan struct{}
	stopOnce              sync.Once
	sweepOnce             sync.Once
	now                   func() time.Time
	logMu                 sync.Mutex
	logState              map[string]*logWindow
}

func New(ctx context.Context, next http.Handler, config *Config, name string) (http.Handler, error) {
	if ctx == nil {
		ctx = context.Background()
	}
	if next == nil {
		return nil, errors.New("next handler missing")
	}
	if config == nil {
		config = CreateConfig()
	}

	apiPrefix, apiSuffix, err := parseAPITemplate(config.API)
	if err != nil {
		return nil, err
	}

	apiTimeoutMs := config.APITimeoutMs
	if apiTimeoutMs <= 0 {
		apiTimeoutMs = 1000
	}

	countries := make(map[string]struct{}, len(config.Countries))
	for i := 0; i < len(config.Countries); i++ {
		code := strings.ToUpper(strings.TrimSpace(config.Countries[i]))
		if code == "" {
			continue
		}
		if !isISO2(code) {
			return nil, fmt.Errorf("invalid country code: %q", config.Countries[i])
		}
		countries[code] = struct{}{}
	}

	trustedProxyCIDRs, err := parseCIDRs(config.TrustedProxyCIDRs, true)
	if err != nil {
		return nil, fmt.Errorf("invalid trustedProxyCIDRs: %w", err)
	}
	allowlist, err := parseCIDRs(config.Allowlist, false)
	if err != nil {
		return nil, fmt.Errorf("invalid allowlist: %w", err)
	}

	positiveTTL, err := parseDuration(config.PositiveTTL, "24h")
	if err != nil || positiveTTL <= 0 {
		return nil, errors.New("invalid positiveTTL")
	}
	negativeTTL, err := parseDuration(config.NegativeTTL, "60s")
	if err != nil || negativeTTL <= 0 {
		return nil, errors.New("invalid negativeTTL")
	}
	errorTTL, err := parseDuration(config.ErrorTTL, "5s")
	if err != nil || errorTTL <= 0 {
		return nil, errors.New("invalid errorTTL")
	}
	sweepInterval, err := parseDuration(config.SweepInterval, "1m")
	if err != nil || sweepInterval <= 0 {
		return nil, errors.New("invalid sweepInterval")
	}

	errorStatusCode := config.ErrorStatusCode
	if errorStatusCode == 0 {
		errorStatusCode = http.StatusServiceUnavailable
	}
	if errorStatusCode < 400 || errorStatusCode > 599 {
		return nil, fmt.Errorf("invalid errorStatusCode: %d", errorStatusCode)
	}

	g := &GeoBlock{
		next:       next,
		name:       name,
		apiPrefix:  apiPrefix,
		apiSuffix:  apiSuffix,
		apiTimeout: time.Duration(apiTimeoutMs) * time.Millisecond,
		client: &http.Client{
			Transport: sharedTransport,
			CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
				return http.ErrUseLastResponse
			},
		},
		countries:             countries,
		allowLocalRequests:    config.AllowLocalRequests,
		allowUnknownCountries: config.AllowUnknownCountries,
		trustedProxyCIDRs:     trustedProxyCIDRs,
		allowlist:             allowlist,
		positiveTTL:           positiveTTL,
		negativeTTL:           negativeTTL,
		errorTTL:              errorTTL,
		sweepInterval:         sweepInterval,
		errorStatusCode:       errorStatusCode,
		logBlocked:            config.LogBlocked,
		ctx:                   ctx,
		stopCh:                make(chan struct{}),
		now:                   time.Now,
		logState:              make(map[string]*logWindow),
	}
	for i := 0; i < cacheShardCount; i++ {
		g.shards[i].entries = make(map[[16]byte]cacheEntry)
		g.shards[i].inflight = make(map[[16]byte]*inflightCall)
	}
	return g, nil
}

func (g *GeoBlock) Close() {
	g.stopOnce.Do(func() {
		close(g.stopCh)
	})
}

func (g *GeoBlock) startSweeper() {
	g.sweepOnce.Do(func() {
		go g.runSweepLoop()
	})
}

func (g *GeoBlock) runSweepLoop() {
	ticker := time.NewTicker(g.sweepInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			g.sweep(g.now())
		case <-g.ctx.Done():
			return
		case <-g.stopCh:
			return
		}
	}
}

func (g *GeoBlock) sweep(now time.Time) {
	for i := 0; i < cacheShardCount; i++ {
		shard := &g.shards[i]
		shard.mu.Lock()
		for k, entry := range shard.entries {
			if !now.Before(entry.expiresAt) {
				delete(shard.entries, k)
			}
		}
		shard.mu.Unlock()
	}
	g.sweepLogState(now)
}

func (g *GeoBlock) sweepLogState(now time.Time) {
	cutoff := now.Add(-time.Minute)
	type flushedEntry struct {
		action     string
		ip         string
		suppressed int
	}
	var flushed []flushedEntry
	g.logMu.Lock()
	for k, v := range g.logState {
		if v.lastAt.Before(cutoff) {
			if v.suppressed > 0 {
				sep := strings.IndexByte(k, 0)
				if sep >= 0 {
					flushed = append(flushed, flushedEntry{
						action:     k[:sep],
						ip:         k[sep+1:],
						suppressed: v.suppressed,
					})
				}
			}
			delete(g.logState, k)
		}
	}
	g.logMu.Unlock()
	for i := 0; i < len(flushed); i++ {
		writeGeoLog(g.name, flushed[i].action, flushed[i].ip, flushed[i].suppressed)
	}
}

func (g *GeoBlock) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	g.startSweeper()
	now := g.now()

	ip, key, trustedOnly, ok := resolveClientIP(r, g.trustedProxyCIDRs)
	if !ok {
		if g.allowUnknownCountries {
			g.next.ServeHTTP(w, r)
			return
		}
		g.emitLog("invalid_client_ip", "")
		writeJSONError(w, http.StatusForbidden, "forbidden")
		return
	}
	if trustedOnly {
		if g.allowLocalRequests && isLocalIP(ip) {
			g.next.ServeHTTP(w, r)
			return
		}
		if g.allowUnknownCountries {
			g.next.ServeHTTP(w, r)
			return
		}
		g.emitLog("trusted_proxy_without_client", ip.String())
		writeJSONError(w, http.StatusForbidden, "forbidden")
		return
	}
	if g.allowLocalRequests && isLocalIP(ip) {
		g.next.ServeHTTP(w, r)
		return
	}
	if containsIP(g.allowlist, ip) {
		g.next.ServeHTTP(w, r)
		return
	}

	entry := g.lookup(r.Context(), ip, key, now)
	switch entry.kind {
	case entryKindCountry:
		if _, allowed := g.countries[entry.country]; allowed {
			g.next.ServeHTTP(w, r)
			return
		}
		g.emitLog("blocked_country", ip.String())
		writeJSONError(w, http.StatusForbidden, "forbidden")
		return
	case entryKindUnknown:
		if g.allowUnknownCountries {
			g.next.ServeHTTP(w, r)
			return
		}
		g.emitLog("blocked_unknown", ip.String())
		writeJSONError(w, http.StatusForbidden, "forbidden")
		return
	case entryKindCanceled:
		writeJSONError(w, g.errorStatusCode, "country lookup canceled")
		return
	default:
		if g.allowUnknownCountries {
			g.next.ServeHTTP(w, r)
			return
		}
		g.emitLog("lookup_error", ip.String())
		writeJSONError(w, g.errorStatusCode, "country lookup unavailable")
		return
	}
}

func (g *GeoBlock) lookup(reqCtx context.Context, ip net.IP, key [16]byte, now time.Time) cacheEntry {
	shard := &g.shards[shardIndex(key)]

	shard.mu.RLock()
	if entry, ok := shard.entries[key]; ok && now.Before(entry.expiresAt) {
		shard.mu.RUnlock()
		return entry
	}
	shard.mu.RUnlock()

	shard.mu.Lock()
	if entry, ok := shard.entries[key]; ok && now.Before(entry.expiresAt) {
		shard.mu.Unlock()
		return entry
	}
	if call, waiting := shard.inflight[key]; waiting {
		shard.mu.Unlock()
		select {
		case <-call.done:
			return call.res
		case <-reqCtx.Done():
			return cacheEntry{kind: entryKindCanceled}
		}
	}
	call := &inflightCall{done: make(chan struct{})}
	shard.inflight[key] = call
	shard.mu.Unlock()

	res := g.fetchCountry(ip)

	shard.mu.Lock()
	if res.kind != entryKindCanceled {
		shard.entries[key] = res
	}
	delete(shard.inflight, key)
	call.res = res
	close(call.done)
	shard.mu.Unlock()

	return res
}

func (g *GeoBlock) fetchCountry(ip net.IP) cacheEntry {
	fetchCtx, cancel := context.WithTimeout(g.ctx, g.apiTimeout)
	defer cancel()

	endpoint := g.apiPrefix + url.PathEscape(ip.String()) + g.apiSuffix
	req, err := http.NewRequestWithContext(fetchCtx, http.MethodGet, endpoint, nil)
	if err != nil {
		return cacheEntry{kind: entryKindError, expiresAt: g.now().Add(g.errorTTL)}
	}
	res, err := g.client.Do(req)
	if err != nil {
		if g.ctx.Err() != nil {
			return cacheEntry{kind: entryKindCanceled}
		}
		return cacheEntry{kind: entryKindError, expiresAt: g.now().Add(g.errorTTL)}
	}
	defer func() {
		_, _ = io.Copy(io.Discard, res.Body)
		_ = res.Body.Close()
	}()

	now := g.now()
	switch res.StatusCode {
	case http.StatusOK:
		body, readErr := io.ReadAll(io.LimitReader(res.Body, 17))
		if readErr != nil || len(body) > 16 {
			return cacheEntry{kind: entryKindError, expiresAt: now.Add(g.errorTTL)}
		}
		code := strings.ToUpper(strings.TrimSpace(string(body)))
		if !isISO2(code) {
			return cacheEntry{kind: entryKindError, expiresAt: now.Add(g.errorTTL)}
		}
		return cacheEntry{kind: entryKindCountry, country: code, expiresAt: now.Add(g.positiveTTL)}
	case http.StatusNotFound:
		return cacheEntry{kind: entryKindUnknown, expiresAt: now.Add(g.negativeTTL)}
	default:
		return cacheEntry{kind: entryKindError, expiresAt: now.Add(g.errorTTL)}
	}
}

type geoLogPayload struct {
	Level      string `json:"level"`
	Plugin     string `json:"plugin"`
	Name       string `json:"name"`
	Action     string `json:"action"`
	ClientIP   string `json:"client_ip"`
	Suppressed int    `json:"suppressed"`
}

func writeGeoLog(name string, action string, ip string, suppressed int) {
	raw, err := json.Marshal(geoLogPayload{
		Level:      "info",
		Plugin:     "geoblock",
		Name:       name,
		Action:     action,
		ClientIP:   ip,
		Suppressed: suppressed,
	})
	if err != nil {
		return
	}
	_, _ = os.Stdout.Write(append(raw, '\n'))
}

func (g *GeoBlock) emitLog(action string, ip string) {
	if !g.logBlocked {
		return
	}
	now := g.now()
	logKey := action + "\x00" + ip
	g.logMu.Lock()
	win, exists := g.logState[logKey]
	if !exists {
		g.logState[logKey] = &logWindow{lastAt: now}
		g.logMu.Unlock()
		writeGeoLog(g.name, action, ip, 0)
		return
	}
	if now.Sub(win.lastAt) < 10*time.Second {
		win.suppressed++
		g.logMu.Unlock()
		return
	}
	suppressed := win.suppressed
	win.suppressed = 0
	win.lastAt = now
	g.logMu.Unlock()
	writeGeoLog(g.name, action, ip, suppressed)
}

func parseAPITemplate(raw string) (string, string, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return "", "", errors.New("api is required")
	}
	if strings.Count(raw, ipPlaceholder) != 1 {
		return "", "", errors.New("api must contain exactly one {ip} placeholder")
	}
	sample := strings.Replace(raw, ipPlaceholder, "192.0.2.1", 1)
	parsed, err := url.Parse(sample)
	if err != nil {
		return "", "", fmt.Errorf("invalid api url: %w", err)
	}
	if (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Host == "" {
		return "", "", errors.New("api must be an absolute http or https url")
	}
	idx := strings.Index(raw, ipPlaceholder)
	return raw[:idx], raw[idx+len(ipPlaceholder):], nil
}

func parseDuration(raw string, fallback string) (time.Duration, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		raw = fallback
	}
	return time.ParseDuration(raw)
}

func parseCIDRs(values []string, strictProxy bool) ([]*net.IPNet, error) {
	out := make([]*net.IPNet, 0, len(values))
	for i := 0; i < len(values); i++ {
		raw := strings.TrimSpace(values[i])
		if raw == "" {
			continue
		}
		if !strings.Contains(raw, "/") {
			ip := net.ParseIP(raw)
			if ip == nil {
				return nil, fmt.Errorf("invalid ip: %s", raw)
			}
			if v4 := ip.To4(); v4 != nil {
				raw = v4.String() + "/32"
			} else {
				raw = ip.To16().String() + "/128"
			}
		}
		addr, network, err := net.ParseCIDR(raw)
		if err != nil {
			return nil, err
		}
		ones, bits := network.Mask.Size()
		if strictProxy {
			if ones == 0 {
				return nil, errors.New("unrestricted proxy cidr denied")
			}
			if bits == 128 && addr.To4() != nil {
				return nil, errors.New("use ipv4 notation for mapped proxy cidr")
			}
		}
		if bits == 128 && network.IP.To4() != nil && ones >= 96 {
			v4 := network.IP.To4()
			mask := net.CIDRMask(ones-96, 32)
			network = &net.IPNet{IP: v4.Mask(mask), Mask: mask}
		}
		out = append(out, network)
	}
	return out, nil
}

func isISO2(code string) bool {
	if len(code) != 2 {
		return false
	}
	return code[0] >= 'A' && code[0] <= 'Z' && code[1] >= 'A' && code[1] <= 'Z'
}

func normalizeIP(ip net.IP) (net.IP, [16]byte, bool) {
	var key [16]byte
	if ip == nil {
		return nil, key, false
	}
	if v4 := ip.To4(); v4 != nil {
		v16 := v4.To16()
		copy(key[:], v16)
		return v4, key, true
	}
	v16 := ip.To16()
	if v16 == nil {
		return nil, key, false
	}
	copy(key[:], v16)
	return v16, key, true
}

func parseRemoteIP(raw string) (net.IP, [16]byte, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		var zero [16]byte
		return nil, zero, false
	}
	host := raw
	if h, _, err := net.SplitHostPort(raw); err == nil {
		host = h
	}
	host = strings.Trim(host, "[]")
	return normalizeIP(net.ParseIP(host))
}

func resolveClientIP(r *http.Request, trusted []*net.IPNet) (net.IP, [16]byte, bool, bool) {
	peer, peerKey, ok := parseRemoteIP(r.RemoteAddr)
	if !ok {
		return nil, peerKey, false, false
	}
	if !containsIP(trusted, peer) {
		return peer, peerKey, false, true
	}
	headers := r.Header.Values("X-Forwarded-For")
	for h := len(headers) - 1; h >= 0; h-- {
		parts := strings.Split(headers[h], ",")
		for i := len(parts) - 1; i >= 0; i-- {
			token := strings.TrimSpace(parts[i])
			if token == "" {
				continue
			}
			hop, hopKey, hopOK := normalizeIP(net.ParseIP(strings.Trim(token, "[]")))
			if !hopOK {
				var zero [16]byte
				return nil, zero, false, false
			}
			if !containsIP(trusted, hop) {
				return hop, hopKey, false, true
			}
		}
	}
	return peer, peerKey, true, true
}

func containsIP(nets []*net.IPNet, ip net.IP) bool {
	if ip == nil {
		return false
	}
	if v4 := ip.To4(); v4 != nil {
		ip = v4
	}
	for i := 0; i < len(nets); i++ {
		if nets[i].Contains(ip) {
			return true
		}
	}
	return false
}

func isLocalIP(ip net.IP) bool {
	if ip == nil {
		return false
	}
	if v4 := ip.To4(); v4 != nil {
		ip = v4
	}
	return ip.IsLoopback() || ip.IsPrivate() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() || ip.IsUnspecified()
}

func shardIndex(key [16]byte) int {
	var hash uint32 = 2166136261
	for i := 0; i < len(key); i++ {
		hash ^= uint32(key[i])
		hash *= 16777619
	}
	return int(hash & (cacheShardCount - 1))
}

func writeJSONError(w http.ResponseWriter, status int, message string) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_, _ = w.Write([]byte(`{"message":"` + message + `"}`))
}
