package supabaseguard

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

type Config struct {
	Mode                  string   `yaml:"mode,omitempty"`
	Profile               string   `yaml:"profile,omitempty"`
	Scope                 string   `yaml:"scope,omitempty"`
	TrustedProxyCIDRs     []string `yaml:"trustedProxyCIDRs,omitempty"`
	Allowlist             []string `yaml:"allowlist,omitempty"`
	CleanupInterval       string   `yaml:"cleanupInterval,omitempty"`
	AuthThreshold         int      `yaml:"authThreshold,omitempty"`
	AuthWindow            string   `yaml:"authWindow,omitempty"`
	AuthBanTime           string   `yaml:"authBanTime,omitempty"`
	ScannerThreshold      int      `yaml:"scannerThreshold,omitempty"`
	ScannerWindow         string   `yaml:"scannerWindow,omitempty"`
	ScannerBanTime        string   `yaml:"scannerBanTime,omitempty"`
	DaemonSocket          string   `yaml:"daemonSocket,omitempty"`
	DaemonURL             string   `yaml:"daemonURL,omitempty"`
	DaemonToken           string   `yaml:"daemonToken,omitempty"`
	SyncInterval          string   `yaml:"syncInterval,omitempty"`
	ProgressiveMultiplier float64  `yaml:"progressiveMultiplier,omitempty"`
	MaxBanTime            string   `yaml:"maxBanTime,omitempty"`
	OffenseHistoryTTL     string   `yaml:"offenseHistoryTTL,omitempty"`
	IPv6BanPrefix         int      `yaml:"ipv6BanPrefix,omitempty"`
	LogMatches            bool     `yaml:"logMatches,omitempty"`
	LogInterval           string   `yaml:"logInterval,omitempty"`
}

func CreateConfig() *Config {
	return &Config{
		Mode:                  "observe",
		Profile:               "project",
		CleanupInterval:       "5m",
		AuthThreshold:         12,
		AuthWindow:            "10m",
		AuthBanTime:           "15m",
		ScannerThreshold:      2,
		ScannerWindow:         "2m",
		ScannerBanTime:        "1h",
		SyncInterval:          "250ms",
		ProgressiveMultiplier: 2,
		MaxBanTime:            "24h",
		OffenseHistoryTTL:     "24h",
		IPv6BanPrefix:         128,
		LogInterval:           "10s",
	}
}

type statusRange struct {
	from int
	to   int
}

type policy struct {
	name      string
	path      *regexp.Regexp
	methods   map[string]struct{}
	statuses  []statusRange
	threshold int
	weight    int
	window    time.Duration
	banTime   time.Duration
}

type Guard struct {
	next              http.Handler
	name              string
	mode              string
	profile           string
	scope             string
	trustedProxyCIDRs []*net.IPNet
	allowlist         []*net.IPNet
	ipv6BanPrefix     int
	logMatches        bool
	policies          []policy
	hub               *guardHub
	observeHub        *guardHub
	ctx               context.Context
	stopCh            chan struct{}
	stopOnce          sync.Once
	watchOnce         sync.Once
	now               func() time.Time
}

func New(ctx context.Context, next http.Handler, config *Config, name string) (http.Handler, error) {
	if ctx == nil {
		ctx = context.Background()
	}
	if next == nil {
		return nil, errors.New("next handler ausente")
	}
	if config == nil {
		config = CreateConfig()
	}

	mode := strings.ToLower(strings.TrimSpace(config.Mode))
	if mode == "" {
		mode = "observe"
	}
	if mode != "observe" && mode != "enforce" {
		return nil, fmt.Errorf("mode invalido: %s", config.Mode)
	}

	profile := strings.ToLower(strings.TrimSpace(config.Profile))
	if profile == "" {
		profile = "project"
	}
	if profile != "project" && profile != "malicious" {
		return nil, fmt.Errorf("profile invalido: %s", config.Profile)
	}

	scope := strings.TrimSpace(config.Scope)
	if scope == "" {
		if profile == "project" {
			return nil, errors.New("scope obrigatorio para profile project")
		}
		scope = "global-malicious"
	}

	cleanupInterval, err := parseDuration(config.CleanupInterval, "5m")
	if err != nil || cleanupInterval <= 0 {
		if err == nil {
			err = errors.New("deve ser maior que zero")
		}
		return nil, fmt.Errorf("cleanupInterval invalido: %w", err)
	}
	syncInterval, err := parseDuration(config.SyncInterval, "250ms")
	if err != nil || syncInterval <= 0 {
		return nil, errors.New("syncInterval invalido")
	}
	logInterval, err := parseDuration(config.LogInterval, "10s")
	if err != nil || logInterval <= 0 {
		return nil, errors.New("logInterval invalido")
	}

	maxBanTime := 24 * time.Hour
	rawMaxBan := strings.TrimSpace(config.MaxBanTime)
	if rawMaxBan == "0" {
		maxBanTime = 0
	} else if rawMaxBan != "" {
		maxBanTime, err = time.ParseDuration(rawMaxBan)
		if err != nil || maxBanTime < 0 {
			return nil, errors.New("maxBanTime invalido")
		}
	}

	offenseHistoryTTL, err := parseDuration(config.OffenseHistoryTTL, "24h")
	if err != nil || offenseHistoryTTL <= 0 {
		return nil, errors.New("offenseHistoryTTL invalido")
	}

	mult := config.ProgressiveMultiplier
	if mult <= 0 {
		mult = 2
	}
	ipv6Prefix := config.IPv6BanPrefix
	if ipv6Prefix == 0 {
		ipv6Prefix = 128
	}
	if ipv6Prefix < 1 || ipv6Prefix > 128 {
		return nil, fmt.Errorf("ipv6BanPrefix invalido: %d", ipv6Prefix)
	}

	allowlist, err := parseCIDRs(config.Allowlist, false)
	if err != nil {
		return nil, fmt.Errorf("allowlist invalida: %w", err)
	}
	trustedProxyCIDRs, err := parseCIDRs(config.TrustedProxyCIDRs, true)
	if err != nil {
		return nil, fmt.Errorf("trustedProxyCIDRs invalido: %w", err)
	}

	policies, err := buildPolicies(profile, config)
	if err != nil {
		return nil, err
	}

	daemonSocket := strings.TrimSpace(config.DaemonSocket)
	daemonURL := strings.TrimSpace(config.DaemonURL)
	endpoint := ""
	if daemonSocket != "" {
		endpoint = "unix:" + daemonSocket
	} else if daemonURL != "" {
		endpoint = "http:" + strings.TrimRight(daemonURL, "/")
	}

	hub := acquireHub(hubOptions{
		endpoint:              endpoint,
		daemonSocket:          daemonSocket,
		daemonURL:             daemonURL,
		daemonToken:           strings.TrimSpace(config.DaemonToken),
		syncInterval:          syncInterval,
		cleanupInterval:       cleanupInterval,
		logInterval:           logInterval,
		progressiveMultiplier: mult,
		maxBanTime:            maxBanTime,
		offenseHistoryTTL:     offenseHistoryTTL,
		now:                   time.Now,
	})
	var observeHub *guardHub
	if mode == "observe" && hub.remote {
		observeHub = newGuardHub(hubOptions{
			syncInterval:          syncInterval,
			cleanupInterval:       cleanupInterval,
			logInterval:           logInterval,
			progressiveMultiplier: mult,
			maxBanTime:            maxBanTime,
			offenseHistoryTTL:     offenseHistoryTTL,
			now:                   time.Now,
		}, false)
	}

	guard := &Guard{
		next:              next,
		name:              name,
		mode:              mode,
		profile:           profile,
		scope:             scope,
		trustedProxyCIDRs: trustedProxyCIDRs,
		allowlist:         allowlist,
		ipv6BanPrefix:     ipv6Prefix,
		logMatches:        config.LogMatches,
		policies:          policies,
		hub:               hub,
		observeHub:        observeHub,
		ctx:               ctx,
		stopCh:            make(chan struct{}),
		now:               time.Now,
	}
	guard.watchContext()
	return guard, nil
}

func (g *Guard) watchContext() {
	go func() {
		select {
		case <-g.ctx.Done():
			g.Close()
		case <-g.stopCh:
		}
	}()
}

func (g *Guard) startLifecycle() {
	g.watchOnce.Do(func() {
		if !g.hub.remote {
			g.hub.ensureLocalSweeper()
		}
		if g.observeHub != nil {
			g.observeHub.ensureLocalSweeper()
		}
	})
}

func (g *Guard) Close() {
	g.stopOnce.Do(func() {
		close(g.stopCh)
		if g.observeHub != nil {
			releaseHub(g.observeHub)
		}
		releaseHub(g.hub)
	})
}

func (g *Guard) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	g.startLifecycle()
	now := g.now()
	nowNs := now.UnixNano()

	key, trustedOnly, ok := resolveClientIP(r, g.trustedProxyCIDRs)
	if !ok {
		if trustedOnly {
			g.hub.logEvent("xff_unresolved", g.scope, g.profile, g.name, key.String(), "proxy", 0, 0, 0)
		}
		g.next.ServeHTTP(w, r)
		return
	}

	ip := key.toIP()
	if containsIP(g.allowlist, ip) || g.hub.isAllowlisted(ip) {
		g.next.ServeHTTP(w, r)
		return
	}

	if ban, banned := g.hub.activeBan(key, g.scope, nowNs); banned {
		if g.mode == "enforce" {
			g.hub.logEvent("blocked", ban.scope, g.profile, g.name, key.String(), ban.rule, 0, ban.offenseCount, ban.expiresAtNs)
			writeBlocked(w, ban.expiresAtNs, nowNs)
			return
		}
		g.hub.logEvent("would_block", ban.scope, g.profile, g.name, key.String(), ban.rule, 0, ban.offenseCount, ban.expiresAtNs)
	} else if g.observeHub != nil {
		if obsBan, obsBanned := g.observeHub.activeBan(key, g.scope, nowNs); obsBanned {
			g.observeHub.logEvent("would_block", obsBan.scope, g.profile, g.name, key.String(), obsBan.rule, 0, obsBan.offenseCount, obsBan.expiresAtNs)
		}
	}

	recorder := &statusWriter{ResponseWriter: w}
	g.next.ServeHTTP(recorder, r)
	status := recorder.statusCode()

	banNet := canonicalBanNet(key, g.ipv6BanPrefix)
	for i := 0; i < len(g.policies); i++ {
		p := g.policies[i]
		if !p.matches(r, status) {
			continue
		}
		targetScope := g.scope
		if g.hub.remote && p.name == "scanner-path" {
			targetScope = "*"
		}
		if g.mode == "observe" {
			tracker := g.hub
			if g.observeHub != nil {
				tracker = g.observeHub
			}
			score, untilNs, _, newlyBanned := tracker.recordHit(key, banNet, targetScope, p, status, now, false)
			if g.logMatches {
				tracker.logEvent("matched", targetScope, g.profile, g.name, key.String(), p.name, status, score, untilNs)
			}
			if newlyBanned {
				tracker.logEvent("would_ban", targetScope, g.profile, g.name, key.String(), p.name, status, score, untilNs)
			}
			continue
		}

		score, untilNs, _, newlyBanned := g.hub.recordHit(key, banNet, targetScope, p, status, now, true)
		if g.logMatches {
			g.hub.logEvent("matched", targetScope, g.profile, g.name, key.String(), p.name, status, score, untilNs)
		}
		if newlyBanned {
			g.hub.logEvent("ban_scheduled", targetScope, g.profile, g.name, key.String(), p.name, status, score, untilNs)
		}
	}
}

func buildPolicies(profile string, config *Config) ([]policy, error) {
	scannerPath, err := regexp.Compile(`(?i)(^|/)(?:\.env[^/]*|\.git(?:/|$)|\.svn(?:/|$)|\.hg(?:/|$)|\.bzr(?:/|$)|\.htaccess(?:$|[/?])|\.htpasswd(?:$|[/?])|wp-admin(?:/|$)|wp-login\.php(?:$|[/?])|phpmyadmin(?:/|$)|pma(?:/|$)|cgi-bin(?:/|$)|server-status(?:$|[/?])|xmlrpc\.php(?:$|[/?])|actuator(?:/|$)|debug/pprof(?:/|$)|global-protect(?:/|$)|ssl-vpn(?:/|$)|owa/auth(?:/|$)|getcfg\.php(?:$|[/?])|aws\.sh(?:$|[/?])|vb\.env(?:$|[/?])|env\.py(?:$|[/?]))`)
	if err != nil {
		return nil, err
	}

	scannerWindow, err := parseDuration(config.ScannerWindow, "2m")
	if err != nil {
		return nil, fmt.Errorf("scannerWindow invalido: %w", err)
	}
	scannerBanTime, err := parseDuration(config.ScannerBanTime, "1h")
	if err != nil {
		return nil, fmt.Errorf("scannerBanTime invalido: %w", err)
	}
	scannerThreshold := config.ScannerThreshold
	if scannerThreshold <= 0 {
		scannerThreshold = 2
	}
	scannerStatuses, err := parseStatusRanges("400-499")
	if err != nil {
		return nil, err
	}

	policies := []policy{
		{
			name:      "scanner-path",
			path:      scannerPath,
			statuses:  scannerStatuses,
			threshold: scannerThreshold,
			weight:    1,
			window:    scannerWindow,
			banTime:   scannerBanTime,
		},
	}

	if profile == "malicious" {
		return policies, nil
	}

	authPath, err := regexp.Compile(`(?i)(^|/)auth/v1/(token|verify|recover)/?$`)
	if err != nil {
		return nil, err
	}
	authWindow, err := parseDuration(config.AuthWindow, "10m")
	if err != nil {
		return nil, fmt.Errorf("authWindow invalido: %w", err)
	}
	authBanTime, err := parseDuration(config.AuthBanTime, "15m")
	if err != nil {
		return nil, fmt.Errorf("authBanTime invalido: %w", err)
	}
	authThreshold := config.AuthThreshold
	if authThreshold <= 0 {
		authThreshold = 12
	}
	authStatuses, err := parseStatusRanges("400,401,403,429")
	if err != nil {
		return nil, err
	}
	policies = append(policies, policy{
		name:      "auth-failure",
		path:      authPath,
		methods:   map[string]struct{}{http.MethodPost: {}},
		statuses:  authStatuses,
		threshold: authThreshold,
		weight:    1,
		window:    authWindow,
		banTime:   authBanTime,
	})

	return policies, nil
}

func parseDuration(value string, fallback string) (time.Duration, error) {
	value = strings.TrimSpace(value)
	if value == "" {
		value = fallback
	}
	return time.ParseDuration(value)
}

func parseStatusRanges(spec string) ([]statusRange, error) {
	parts := strings.Split(spec, ",")
	ranges := make([]statusRange, 0, len(parts))
	for i := 0; i < len(parts); i++ {
		part := strings.TrimSpace(parts[i])
		if part == "" {
			continue
		}
		bounds := strings.SplitN(part, "-", 2)
		from, err := strconv.Atoi(strings.TrimSpace(bounds[0]))
		if err != nil || from < 100 || from > 599 {
			return nil, fmt.Errorf("status invalido: %s", part)
		}
		to := from
		if len(bounds) == 2 {
			to, err = strconv.Atoi(strings.TrimSpace(bounds[1]))
			if err != nil || to < from || to > 599 {
				return nil, fmt.Errorf("intervalo de status invalido: %s", part)
			}
		}
		ranges = append(ranges, statusRange{from: from, to: to})
	}
	return ranges, nil
}

func (p policy) matches(r *http.Request, status int) bool {
	if len(p.methods) > 0 {
		if _, ok := p.methods[strings.ToUpper(r.Method)]; !ok {
			return false
		}
	}
	if !p.path.MatchString(r.URL.Path) {
		return false
	}
	for i := 0; i < len(p.statuses); i++ {
		item := p.statuses[i]
		if status >= item.from && status <= item.to {
			return true
		}
	}
	return false
}

func writeBlocked(w http.ResponseWriter, expiresAtNs int64, nowNs int64) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	if expiresAtNs == 0 {
		w.WriteHeader(http.StatusForbidden)
		_, _ = w.Write([]byte(`{"message":"forbidden"}`))
		return
	}
	remaining := time.Duration(expiresAtNs - nowNs)
	seconds := int64(remaining / time.Second)
	if remaining%time.Second != 0 {
		seconds++
	}
	if seconds < 1 {
		seconds = 1
	}
	w.Header().Set("Retry-After", strconv.FormatInt(seconds, 10))
	w.WriteHeader(http.StatusTooManyRequests)
	_, _ = w.Write([]byte(`{"message":"too many abusive requests"}`))
}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (w *statusWriter) statusCode() int {
	if w.status == 0 {
		return http.StatusOK
	}
	return w.status
}

func (w *statusWriter) WriteHeader(status int) {
	if w.status != 0 {
		return
	}
	w.status = status
	w.ResponseWriter.WriteHeader(status)
}

func (w *statusWriter) Write(body []byte) (int, error) {
	if w.status == 0 {
		w.WriteHeader(http.StatusOK)
	}
	return w.ResponseWriter.Write(body)
}

func (w *statusWriter) Flush() {
	if w.status == 0 {
		w.WriteHeader(http.StatusOK)
	}
	if flusher, ok := w.ResponseWriter.(http.Flusher); ok {
		flusher.Flush()
	}
}

func (w *statusWriter) Hijack() (net.Conn, *bufio.ReadWriter, error) {
	hijacker, ok := w.ResponseWriter.(http.Hijacker)
	if !ok {
		return nil, nil, errors.New("response writer nao suporta hijack")
	}
	return hijacker.Hijack()
}

func (w *statusWriter) Push(target string, options *http.PushOptions) error {
	pusher, ok := w.ResponseWriter.(http.Pusher)
	if !ok {
		return http.ErrNotSupported
	}
	return pusher.Push(target, options)
}

func (w *statusWriter) ReadFrom(reader io.Reader) (int64, error) {
	if w.status == 0 {
		w.WriteHeader(http.StatusOK)
	}
	if readerFrom, ok := w.ResponseWriter.(io.ReaderFrom); ok {
		return readerFrom.ReadFrom(reader)
	}
	return io.Copy(struct{ io.Writer }{w.ResponseWriter}, reader)
}

func (w *statusWriter) Unwrap() http.ResponseWriter {
	return w.ResponseWriter
}
