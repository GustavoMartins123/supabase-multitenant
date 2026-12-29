package store

import (
	"context"
	"fmt"
	"math"
	"net"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/GustavoMartins123/guard-daemon/internal/ipkey"
)

type fakeClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *fakeClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *fakeClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

func TestWALPersistenceCompactionAndTornTail(t *testing.T) {
	dir := t.TempDir()
	clock := &fakeClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	_, staticNet, _ := net.ParseCIDR("192.0.2.0/24")

	s, err := New(Config{
		DataDir:         dir,
		StaticAllowlist: []*net.IPNet{staticNet},
		Now:             clock.Now,
	})
	if err != nil {
		t.Fatal(err)
	}

	if _, err := s.ManualBan("203.0.113.10", "*", "abuse", time.Hour, false); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ManualBan("203.0.113.11", "*", "perm", 0, true); err != nil {
		t.Fatal(err)
	}
	if _, _, err := s.AddAllowlist("198.51.100.0/24"); err != nil {
		t.Fatal(err)
	}
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}

	walPath := filepath.Join(dir, "state.wal")
	f, err := os.OpenFile(walPath, os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		t.Fatal(err)
	}
	_, _ = f.WriteString(`{"c":"deadbeef","e":{"op":"ban"`)
	_ = f.Close()

	s2, err := New(Config{
		DataDir:         dir,
		StaticAllowlist: []*net.IPNet{staticNet},
		Now:             clock.Now,
	})
	if err != nil {
		t.Fatalf("expected torn tail ignored, got error: %v", err)
	}
	defer s2.Close()

	k1, _ := ipkey.Parse("203.0.113.10")
	if _, banned := s2.Check(k1, "proj-a", clock.Now().UnixNano()); !banned {
		t.Fatal("expected temporary ban persisted across restart")
	}
	k2, _ := ipkey.Parse("203.0.113.11")
	if rec, banned := s2.Check(k2, "proj-b", clock.Now().UnixNano()); !banned || rec.ExpiresAtNs != 0 {
		t.Fatal("expected permanent ban persisted across restart")
	}
	if err := s2.DeleteAllowlist("192.0.2.0/24"); err != ErrStaticAllowlist {
		t.Fatalf("expected ErrStaticAllowlist, got %v", err)
	}
	allow := s2.ListAllowlist()
	if len(allow.Dynamic) != 1 || allow.Dynamic[0] != "198.51.100.0/24" {
		t.Fatalf("expected dynamic allowlist persisted, got %+v", allow)
	}
}

func TestProgressiveTTLNoExtensionAndCrossRoutePromotion(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	s, err := New(Config{
		ProgressiveMultiplier:   2,
		MaxBanTime:              24 * time.Hour,
		OffenseHistoryTTL:       24 * time.Hour,
		CrossRoutePromoteScopes: 2,
		Now:                     clock.Now,
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()

	ev := func(ip, scope, rule string, count int, baseMs int64) []BanRecord {
		up, _, _, _ := s.IngestEvents("", []EventInput{{
			IP:        ip,
			Scope:     scope,
			Rule:      rule,
			Count:     count,
			LastAtNs:  clock.Now().UnixNano(),
			Threshold: 2,
			WindowMs:  120000,
			BaseBanMs: baseMs,
		}})
		return up
	}

	up := ev("203.0.113.50", "proj-a", "scanner-path", 2, 60000)
	if len(up) != 1 || up[0].Scope != "*" || up[0].OffenseCount != 1 {
		t.Fatalf("expected global scanner ban count=1, got %+v", up)
	}
	firstExpiry := up[0].ExpiresAtNs

	upDup := ev("203.0.113.50", "proj-a", "scanner-path", 5, 60000)
	if len(upDup) != 0 {
		t.Fatalf("blocked hits must not extend ban, got %+v", upDup)
	}
	k, _ := ipkey.Parse("203.0.113.50")
	if rec, ok := s.Check(k, "proj-b", clock.Now().UnixNano()); !ok || rec.ExpiresAtNs != firstExpiry || rec.OffenseCount != 1 {
		t.Fatalf("unexpected active ban: %+v ok=%v", rec, ok)
	}

	clock.Advance(61 * time.Second)
	up2 := ev("203.0.113.50", "proj-b", "scanner-path", 2, 60000)
	if len(up2) != 1 || up2[0].OffenseCount != 2 {
		t.Fatalf("expected progressive offense count=2, got %+v", up2)
	}
	gotDur := time.Duration(up2[0].ExpiresAtNs - clock.Now().UnixNano())
	if gotDur != 2*time.Minute {
		t.Fatalf("expected doubled ban duration 2m, got %s", gotDur)
	}

	upA := ev("203.0.113.60", "proj-a", "auth-failure", 2, 60000)
	if len(upA) != 1 || upA[0].Scope != "proj-a" {
		t.Fatalf("expected proj-a auth ban, got %+v", upA)
	}
	ka, _ := ipkey.Parse("203.0.113.60")
	if _, ok := s.Check(ka, "proj-b", clock.Now().UnixNano()); ok {
		t.Fatal("single-project auth ban must not block proj-b")
	}
	upB := ev("203.0.113.60", "proj-b", "auth-failure", 2, 60000)
	if len(upB) != 2 || upB[1].Scope != "*" || upB[1].Rule != "cross-route" {
		t.Fatalf("expected cross-route promotion on 2nd project, got %+v", upB)
	}
	if _, ok := s.Check(ka, "proj-c", clock.Now().UnixNano()); !ok {
		t.Fatal("promoted cross-route ban must block proj-c")
	}
}

func TestMemoryPressureNeverEvictsActiveBansAndShedsSingleHits(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	var highPressure bool
	s, err := New(Config{
		Now: clock.Now,
		PressureFn: func() (uint64, uint64, bool) {
			if highPressure {
				return 95, 100, true
			}
			return 10, 100, true
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()

	if _, err := s.ManualBan("203.0.113.1", "*", "keep-me", time.Hour, false); err != nil {
		t.Fatal(err)
	}
	events := make([]EventInput, 0, 100)
	for i := 0; i < 100; i++ {
		events = append(events, EventInput{
			IP:        fmt.Sprintf("198.51.100.%d", i+1),
			Scope:     "*",
			Rule:      "scanner-path",
			Count:     1,
			Threshold: 3,
			WindowMs:  120000,
			BaseBanMs: 60000,
		})
	}
	s.IngestEvents("batch-1", events)
	s.IngestEvents("batch-1", events)
	if got := s.Metrics().EventsReceivedTotal; got != 100 {
		t.Fatalf("expected idempotent batch dedup at 100 events, got %d", got)
	}

	highPressure = true
	s.checkMemoryPressure()

	k, _ := ipkey.Parse("203.0.113.1")
	if _, ok := s.Check(k, "*", clock.Now().UnixNano()); !ok {
		t.Fatal("active ban must NEVER be evicted under memory pressure")
	}
	m := s.Metrics()
	if m.TrackedClients != 0 || m.MemoryPressureEvictionsTotal != 100 {
		t.Fatalf("expected 100 single-hit unbanned windows shed, got tracked=%d evicted=%d", m.TrackedClients, m.MemoryPressureEvictionsTotal)
	}
}

func TestAllowlistRemovesOverlappingBanAndSyncWakes(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	s, err := New(Config{Now: clock.Now})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()

	snap := s.Sync(context.Background(), "", 0, 0)
	if snap.Mode != "snapshot" || snap.Epoch != s.Epoch() {
		t.Fatalf("expected snapshot sync, got %+v", snap)
	}

	done := make(chan SyncResponse, 1)
	go func() {
		done <- s.Sync(context.Background(), snap.Epoch, snap.Seq, 5*time.Second)
	}()
	time.Sleep(25 * time.Millisecond)
	start := time.Now()
	if _, err := s.ManualBan("198.51.100.7", "*", "test", time.Hour, false); err != nil {
		t.Fatal(err)
	}
	delta := <-done
	if elapsed := time.Since(start); elapsed > 500*time.Millisecond {
		t.Fatalf("expected long-poll wakeup fast, took %s", elapsed)
	}
	if delta.Mode != "delta" || len(delta.Upserts) != 1 {
		t.Fatalf("expected delta with 1 upsert, got %+v", delta)
	}

	_, removed, err := s.AddAllowlist("198.51.100.0/24")
	if err != nil || removed != 1 {
		t.Fatalf("expected overlapping ban removed, got removed=%d err=%v", removed, err)
	}
	delta2 := s.Sync(context.Background(), delta.Epoch, delta.Seq, 0)
	if len(delta2.Removes) != 1 || delta2.Removes[0].CIDR != "198.51.100.7/32" {
		t.Fatalf("expected removal delta, got %+v", delta2)
	}
	if !delta2.AllowlistUpdated || len(delta2.Allowlist) != 1 || delta2.Allowlist[0] != "198.51.100.0/24" {
		t.Fatalf("expected allowlist update in delta, got %+v", delta2)
	}
	if err := s.DeleteAllowlist("198.51.100.0/24"); err != nil {
		t.Fatal(err)
	}
	delta3 := s.Sync(context.Background(), delta2.Epoch, delta2.Seq, 0)
	if !delta3.AllowlistUpdated || len(delta3.Allowlist) != 0 {
		t.Fatalf("expected empty allowlist update delta after delete, got %+v", delta3)
	}
}

func TestStrikeVersionMonotonicAcrossReplaceAndPressureShed(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	highPressure := false
	s, err := New(Config{
		Now:           clock.Now,
		SweepInterval: time.Hour,
		PressureFn: func() (uint64, uint64, bool) {
			if highPressure {
				return 95, 100, true
			}
			return 10, 100, true
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()

	send := func() []BanRecord {
		up, _, _, _ := s.IngestEvents("", []EventInput{{
			IP:        "203.0.113.70",
			Scope:     "*",
			Rule:      "scanner-path",
			Count:     1,
			LastAtNs:  clock.Now().UnixNano(),
			Threshold: 2,
			WindowMs:  10000,
			BaseBanMs: 60000,
		}})
		return up
	}

	send()
	clock.Advance(11 * time.Second)
	s.metaMu.Lock()
	nowNs := clock.Now().UnixNano()
	sk := strikeKey{cidr: "203.0.113.70/32", scope: "*", rule: "scanner-path"}
	s.nextStrikeVersion++
	replacement := &strikeState{
		key:       sk,
		count:     1,
		firstAtNs: nowNs,
		lastAtNs:  nowNs,
		windowEnd: nowNs + int64(10*time.Second),
		version:   s.nextStrikeVersion,
	}
	s.strikes[sk] = replacement
	s.strikeHeap.pushEntry(strikeMapKey(sk), replacement.windowEnd, replacement.version)
	s.sweepExpiredLocked(nowNs, true)
	_, stillPresent := s.strikes[sk]
	s.metaMu.Unlock()
	if !stillPresent {
		t.Fatal("stale strike heap entry deleted replaced active strike window")
	}

	highPressure = true
	s.checkMemoryPressure()
	highPressure = false

	send()
	clock.Advance(5 * time.Second)
	s.metaMu.Lock()
	s.sweepExpiredLocked(clock.Now().UnixNano(), true)
	_, survivesSweep := s.strikes[sk]
	s.metaMu.Unlock()
	if !survivesSweep {
		t.Fatal("re-created strike window after pressure shedding was deleted by stale heap entry")
	}
	if up := send(); len(up) != 1 {
		t.Fatalf("expected second hit to ban using surviving strike window, got %+v", up)
	}
}

func TestAllowlistedManualBanEventsAndOverflowGuard(t *testing.T) {
	clock := &fakeClock{now: time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)}
	_, staticNet, _ := net.ParseCIDR("192.0.2.0/24")
	s, err := New(Config{
		StaticAllowlist:       []*net.IPNet{staticNet},
		ProgressiveMultiplier: 2,
		MaxBanTime:            0,
		OffenseHistoryTTL:     24 * time.Hour,
		Now:                   clock.Now,
	})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()

	if _, err := s.ManualBan("192.0.2.77", "*", "nope", time.Hour, false); err != ErrAllowlisted {
		t.Fatalf("expected ErrAllowlisted for ManualBan on allowlisted target, got %v", err)
	}
	if bans, _ := s.ListBans("", false); len(bans) != 0 {
		t.Fatalf("expected no ghost bans, got %+v", bans)
	}
	up, skipped, _, _ := s.IngestEvents("", []EventInput{{
		IP:        "192.0.2.77",
		Scope:     "*",
		Rule:      "scanner-path",
		Count:     2,
		Threshold: 2,
		WindowMs:  60000,
		BaseBanMs: 60000,
	}})
	if len(up) != 0 || len(skipped) != 1 || skipped[0].CIDR != "192.0.2.77/32" || skipped[0].Reason != "allowlisted" {
		t.Fatalf("expected skipped allowlisted event, got up=%+v skipped=%+v", up, skipped)
	}

	if got := addDurationNs(math.MaxInt64-10, time.Hour); got != math.MaxInt64 {
		t.Fatalf("expected saturation to MaxInt64, got %d", got)
	}
	s.metaMu.Lock()
	s.setOffenseLocked(OffenseHistory{
		CIDR:        "203.0.113.88/32",
		Scope:       "*",
		Count:       1000,
		LastBanAtNs: clock.Now().UnixNano(),
		ExpiresAtNs: math.MaxInt64,
	})
	rec, off := s.issueProgressiveBanLocked("203.0.113.88/32", "*", "scanner-path", "auto", "", time.Hour, math.MaxInt64-int64(time.Minute))
	s.metaMu.Unlock()
	if rec.ExpiresAtNs != math.MaxInt64 || off.ExpiresAtNs != math.MaxInt64 {
		t.Fatalf("expected overflow-safe MaxInt64 expiries, got ban=%d offense=%d", rec.ExpiresAtNs, off.ExpiresAtNs)
	}

	if _, err := s.ManualBan("203.0.113.99", "*", "first", time.Second, false); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Unban("203.0.113.99", "*", false); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ManualBan("203.0.113.99", "*", "second", time.Hour, false); err != nil {
		t.Fatal(err)
	}
	clock.Advance(2 * time.Second)
	s.metaMu.Lock()
	s.sweepExpiredLocked(clock.Now().UnixNano(), true)
	s.metaMu.Unlock()
	k, _ := ipkey.Parse("203.0.113.99")
	if _, banned := s.Check(k, "*", clock.Now().UnixNano()); !banned {
		t.Fatal("stale ban heap entry deleted re-created active ban")
	}
}
