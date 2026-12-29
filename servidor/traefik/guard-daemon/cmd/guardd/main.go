package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/GustavoMartins123/guard-daemon/internal/api"
	"github.com/GustavoMartins123/guard-daemon/internal/ipkey"
	"github.com/GustavoMartins123/guard-daemon/internal/store"
)

var hex64Re = regexp.MustCompile(`^[0-9a-f]{64}$`)

func envOrDefault(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

func main() {
	sockPath := envOrDefault("GUARD_SOCKET_PATH", "/run/guard/guard.sock")
	if len(os.Args) > 1 {
		switch os.Args[1] {
		case "--healthcheck":
			if err := runHealthcheck(sockPath); err != nil {
				fmt.Fprintf(os.Stderr, "healthcheck failed: %v\n", err)
				os.Exit(1)
			}
			return
		case "ctl":
			if err := runCTL(sockPath, os.Args[2:]); err != nil {
				fmt.Fprintf(os.Stderr, "ctl error: %v\n", err)
				os.Exit(1)
			}
			return
		}
	}
	if err := runDaemon(sockPath); err != nil {
		fmt.Fprintf(os.Stderr, "guardd fatal: %v\n", err)
		os.Exit(1)
	}
}

func newUnixClient(sockPath string) *http.Client {
	transport := &http.Transport{
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", sockPath)
		},
	}
	return &http.Client{Transport: transport}
}

func runHealthcheck(sockPath string) error {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://unix/healthz", nil)
	if err != nil {
		return err
	}
	res, err := newUnixClient(sockPath).Do(req)
	if err != nil {
		return err
	}
	defer func() {
		_, _ = io.Copy(io.Discard, res.Body)
		_ = res.Body.Close()
	}()
	if res.StatusCode != http.StatusOK {
		return fmt.Errorf("unexpected status %d", res.StatusCode)
	}
	return nil
}

func runCTL(sockPath string, args []string) error {
	if len(args) == 0 {
		return errors.New("usage: guardd ctl <list|ban|unban|allow|stats|metrics> [flags]")
	}
	client := newUnixClient(sockPath)
	doReq := func(method, path string, body any) (int, []byte, error) {
		var reader io.Reader
		if body != nil {
			raw, err := json.Marshal(body)
			if err != nil {
				return 0, nil, err
			}
			reader = bytes.NewReader(raw)
		}
		req, err := http.NewRequestWithContext(context.Background(), method, "http://unix"+path, reader)
		if err != nil {
			return 0, nil, err
		}
		if body != nil {
			req.Header.Set("Content-Type", "application/json")
		}
		res, err := client.Do(req)
		if err != nil {
			return 0, nil, err
		}
		defer res.Body.Close()
		out, err := io.ReadAll(res.Body)
		return res.StatusCode, out, err
	}

	switch args[0] {
	case "stats":
		code, out, err := doReq(http.MethodGet, "/healthz", nil)
		if err != nil {
			return err
		}
		fmt.Println(string(out))
		if code != http.StatusOK {
			return fmt.Errorf("status %d", code)
		}
		return nil
	case "metrics":
		code, out, err := doReq(http.MethodGet, "/metrics", nil)
		if err != nil {
			return err
		}
		fmt.Print(string(out))
		if code != http.StatusOK {
			return fmt.Errorf("status %d", code)
		}
		return nil
	case "list":
		fs := flag.NewFlagSet("list", flag.ContinueOnError)
		scope := fs.String("scope", "", "filter by scope")
		includeExpired := fs.Bool("include-expired", false, "include expired bans")
		if err := fs.Parse(args[1:]); err != nil {
			return err
		}
		path := "/v1/bans"
		var params []string
		if *scope != "" {
			params = append(params, "scope="+url.QueryEscape(*scope))
		}
		if *includeExpired {
			params = append(params, "include_expired=true")
		}
		if len(params) > 0 {
			path += "?" + strings.Join(params, "&")
		}
		code, out, err := doReq(http.MethodGet, path, nil)
		if err != nil {
			return err
		}
		fmt.Println(string(out))
		if code != http.StatusOK {
			return fmt.Errorf("status %d", code)
		}
		return nil
	case "ban":
		if len(args) < 2 {
			return errors.New("usage: guardd ctl ban <ip|cidr> [--scope S] [--duration D] [--reason R]")
		}
		target := args[1]
		fs := flag.NewFlagSet("ban", flag.ContinueOnError)
		scope := fs.String("scope", "*", "ban scope")
		duration := fs.String("duration", "1h", "ban duration (or 0/permanent)")
		reason := fs.String("reason", "", "optional reason")
		if err := fs.Parse(args[2:]); err != nil {
			return err
		}
		code, out, err := doReq(http.MethodPost, "/v1/ban", map[string]string{
			"target":   target,
			"scope":    *scope,
			"duration": *duration,
			"reason":   *reason,
		})
		if err != nil {
			return err
		}
		fmt.Println(string(out))
		if code != http.StatusOK {
			return fmt.Errorf("status %d", code)
		}
		return nil
	case "unban":
		if len(args) < 2 {
			return errors.New("usage: guardd ctl unban <ip|cidr> [--scope S] [--reset-offenses]")
		}
		target := args[1]
		fs := flag.NewFlagSet("unban", flag.ContinueOnError)
		scope := fs.String("scope", "*", "ban scope or 'all'")
		reset := fs.Bool("reset-offenses", false, "reset progressive offense history")
		if err := fs.Parse(args[2:]); err != nil {
			return err
		}
		code, out, err := doReq(http.MethodPost, "/v1/unban", map[string]any{
			"target":         target,
			"scope":          *scope,
			"reset_offenses": *reset,
		})
		if err != nil {
			return err
		}
		fmt.Println(string(out))
		if code != http.StatusOK {
			return fmt.Errorf("status %d", code)
		}
		return nil
	case "allow":
		if len(args) < 2 {
			return errors.New("usage: guardd ctl allow <list|add|del> [cidr]")
		}
		switch args[1] {
		case "list":
			code, out, err := doReq(http.MethodGet, "/v1/allowlist", nil)
			if err != nil {
				return err
			}
			fmt.Println(string(out))
			if code != http.StatusOK {
				return fmt.Errorf("status %d", code)
			}
			return nil
		case "add":
			if len(args) < 3 {
				return errors.New("usage: guardd ctl allow add <ip|cidr>")
			}
			code, out, err := doReq(http.MethodPost, "/v1/allowlist", map[string]string{"cidr": args[2]})
			if err != nil {
				return err
			}
			fmt.Println(string(out))
			if code != http.StatusOK {
				return fmt.Errorf("status %d", code)
			}
			return nil
		case "del":
			if len(args) < 3 {
				return errors.New("usage: guardd ctl allow del <ip|cidr>")
			}
			code, out, err := doReq(http.MethodDelete, "/v1/allowlist", map[string]string{"cidr": args[2]})
			if err != nil {
				return err
			}
			fmt.Println(string(out))
			if code != http.StatusOK {
				return fmt.Errorf("status %d", code)
			}
			return nil
		default:
			return fmt.Errorf("unknown allow subcommand: %s", args[1])
		}
	default:
		return fmt.Errorf("unknown ctl command: %s", args[0])
	}
}

func runDaemon(sockPath string) error {
	dataDir := envOrDefault("GUARD_DATA_DIR", "/var/lib/guard")
	httpListen := strings.TrimSpace(os.Getenv("GUARD_HTTP_LISTEN"))
	apiToken := strings.TrimSpace(os.Getenv("GUARD_API_TOKEN"))
	if httpListen != "" && !hex64Re.MatchString(apiToken) {
		return errors.New("GUARD_API_TOKEN must be 64 lowercase hex characters when GUARD_HTTP_LISTEN is set")
	}

	mult := 2.0
	if raw := strings.TrimSpace(os.Getenv("GUARD_PROGRESSIVE_MULTIPLIER")); raw != "" {
		v, err := strconv.ParseFloat(raw, 64)
		if err != nil || v <= 0 {
			return fmt.Errorf("invalid GUARD_PROGRESSIVE_MULTIPLIER: %s", raw)
		}
		mult = v
	}

	maxBanTime := 24 * time.Hour
	if raw := strings.TrimSpace(os.Getenv("GUARD_MAX_BAN_TIME")); raw != "" {
		if raw == "0" {
			maxBanTime = 0
		} else {
			d, err := time.ParseDuration(raw)
			if err != nil || d < 0 {
				return fmt.Errorf("invalid GUARD_MAX_BAN_TIME: %s", raw)
			}
			maxBanTime = d
		}
	}

	offenseTTL := 24 * time.Hour
	if raw := strings.TrimSpace(os.Getenv("GUARD_OFFENSE_HISTORY_TTL")); raw != "" {
		d, err := time.ParseDuration(raw)
		if err != nil || d <= 0 {
			return fmt.Errorf("invalid GUARD_OFFENSE_HISTORY_TTL: %s", raw)
		}
		offenseTTL = d
	}

	promoteScopes := 0
	if raw := strings.TrimSpace(os.Getenv("GUARD_CROSS_ROUTE_PROMOTE_SCOPES")); raw != "" {
		v, err := strconv.Atoi(raw)
		if err != nil || v < 0 {
			return fmt.Errorf("invalid GUARD_CROSS_ROUTE_PROMOTE_SCOPES: %s", raw)
		}
		promoteScopes = v
	}

	ipv6Prefix := 128
	if raw := strings.TrimSpace(os.Getenv("GUARD_IPV6_BAN_PREFIX")); raw != "" {
		v, err := strconv.Atoi(raw)
		if err != nil || v < 1 || v > 128 {
			return fmt.Errorf("invalid GUARD_IPV6_BAN_PREFIX: %s", raw)
		}
		ipv6Prefix = v
	}

	groupCommit := 50 * time.Millisecond
	if raw := strings.TrimSpace(os.Getenv("GUARD_GROUP_COMMIT_INTERVAL")); raw != "" {
		d, err := time.ParseDuration(raw)
		if err != nil || d <= 0 {
			return fmt.Errorf("invalid GUARD_GROUP_COMMIT_INTERVAL: %s", raw)
		}
		groupCommit = d
	}

	sweepInterval := time.Second
	if raw := strings.TrimSpace(os.Getenv("GUARD_SWEEP_INTERVAL")); raw != "" {
		d, err := time.ParseDuration(raw)
		if err != nil || d <= 0 {
			return fmt.Errorf("invalid GUARD_SWEEP_INTERVAL: %s", raw)
		}
		sweepInterval = d
	}

	var allowlist []*net.IPNet
	if raw := strings.TrimSpace(os.Getenv("GUARD_ALLOWLIST")); raw != "" {
		for _, item := range strings.Split(raw, ",") {
			item = strings.TrimSpace(item)
			if item == "" {
				continue
			}
			n, err := ipkey.ParseCIDR(item, false)
			if err != nil {
				return fmt.Errorf("invalid GUARD_ALLOWLIST entry %q: %w", item, err)
			}
			allowlist = append(allowlist, n)
		}
	}

	st, err := store.New(store.Config{
		DataDir:                 dataDir,
		ProgressiveMultiplier:   mult,
		MaxBanTime:              maxBanTime,
		OffenseHistoryTTL:       offenseTTL,
		CrossRoutePromoteScopes: promoteScopes,
		StaticAllowlist:         allowlist,
		IPv6BanPrefix:           ipv6Prefix,
		GroupCommitInterval:     groupCommit,
		SweepInterval:           sweepInterval,
	})
	if err != nil {
		return err
	}

	if err := os.MkdirAll(filepath.Dir(sockPath), 0o750); err != nil {
		_ = st.Close()
		return err
	}
	if err := os.Remove(sockPath); err != nil && !errors.Is(err, os.ErrNotExist) {
		_ = st.Close()
		return err
	}
	unixLn, err := net.Listen("unix", sockPath)
	if err != nil {
		_ = st.Close()
		return err
	}
	if err := os.Chmod(sockPath, 0o660); err != nil {
		_ = unixLn.Close()
		_ = st.Close()
		return err
	}

	unixSrv := &http.Server{Handler: api.NewHandler(st, ""), ReadHeaderTimeout: 5 * time.Second}
	var tcpSrv *http.Server
	var tcpLn net.Listener
	if httpListen != "" {
		tcpLn, err = net.Listen("tcp", httpListen)
		if err != nil {
			_ = unixLn.Close()
			_ = os.Remove(sockPath)
			_ = st.Close()
			return err
		}
		tcpSrv = &http.Server{Handler: api.NewHandler(st, apiToken), ReadHeaderTimeout: 5 * time.Second}
	}

	errCh := make(chan error, 2)
	go func() {
		if err := unixSrv.Serve(unixLn); err != nil && !errors.Is(err, http.ErrServerClosed) {
			errCh <- err
		}
	}()
	if tcpSrv != nil {
		go func() {
			if err := tcpSrv.Serve(tcpLn); err != nil && !errors.Is(err, http.ErrServerClosed) {
				errCh <- err
			}
		}()
	}

	fmt.Fprintf(os.Stdout, "{\"level\":\"info\",\"component\":\"guard-daemon\",\"action\":\"started\",\"epoch\":%q,\"socket\":%q,\"http_listen\":%q}\n", st.Epoch(), sockPath, httpListen)

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)
	select {
	case sig := <-sigCh:
		fmt.Fprintf(os.Stdout, "{\"level\":\"info\",\"component\":\"guard-daemon\",\"action\":\"stopping\",\"signal\":%q}\n", sig.String())
	case srvErr := <-errCh:
		_ = unixSrv.Close()
		if tcpSrv != nil {
			_ = tcpSrv.Close()
		}
		_ = os.Remove(sockPath)
		_ = st.Close()
		return srvErr
	}

	st.BeginShutdown()
	_ = unixSrv.Shutdown(context.Background())
	if tcpSrv != nil {
		_ = tcpSrv.Shutdown(context.Background())
	}
	_ = os.Remove(sockPath)
	return st.Close()
}
