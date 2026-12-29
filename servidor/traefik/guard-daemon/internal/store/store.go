package store

import (
	"container/list"
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"math"
	"net"
	"runtime"
	"sort"
	"sync"
	"sync/atomic"
	"time"

	"github.com/GustavoMartins123/guard-daemon/internal/ipkey"
)

const shardCount = 64

var (
	ErrStaticAllowlist = errors.New("cannot delete static allowlist entry")
	ErrAllowlisted     = errors.New("target is allowlisted")
	ErrNotFound        = errors.New("entry not found")
	ErrInvalidInput    = errors.New("invalid input")
)

type Config struct {
	DataDir                 string
	ProgressiveMultiplier   float64
	MaxBanTime              time.Duration
	OffenseHistoryTTL       time.Duration
	CrossRoutePromoteScopes int
	StaticAllowlist         []*net.IPNet
	IPv6BanPrefix           int
	GroupCommitInterval     time.Duration
	SweepInterval           time.Duration
	PressureCheckInterval   time.Duration
	ChangeLogRetention      time.Duration
	Now                     func() time.Time
	PressureFn              func() (used uint64, limit uint64, ok bool)
}

type BanRecord struct {
	CIDR         string `json:"cidr"`
	Scope        string `json:"scope"`
	Rule         string `json:"rule"`
	Source       string `json:"source"`
	Reason       string `json:"reason,omitempty"`
	CreatedAtNs  int64  `json:"created_at_ns"`
	ExpiresAtNs  int64  `json:"expires_at_ns"`
	OffenseCount int    `json:"offense_count"`
	Seq          uint64 `json:"seq"`
}

type RemovalRecord struct {
	CIDR  string `json:"cidr"`
	Scope string `json:"scope"`
	Seq   uint64 `json:"seq"`
}

type OffenseHistory struct {
	CIDR        string `json:"cidr"`
	Scope       string `json:"scope"`
	Count       int    `json:"offense_count"`
	LastBanAtNs int64  `json:"last_ban_at_ns"`
	ExpiresAtNs int64  `json:"history_expires_at_ns"`
}

type EventInput struct {
	IP        string `json:"ip"`
	Scope     string `json:"scope"`
	Rule      string `json:"rule"`
	Count     int    `json:"count"`
	FirstAtNs int64  `json:"first_at_ns"`
	LastAtNs  int64  `json:"last_at_ns"`
	Status    int    `json:"status"`
	Threshold int    `json:"threshold"`
	WindowMs  int64  `json:"window_ms"`
	BaseBanMs int64  `json:"base_ban_ms"`
}

type SkippedEvent struct {
	IP     string `json:"ip"`
	CIDR   string `json:"cidr"`
	Scope  string `json:"scope"`
	Reason string `json:"reason"`
}

type SyncResponse struct {
	Mode             string          `json:"mode"`
	Epoch            string          `json:"epoch"`
	Seq              uint64          `json:"seq"`
	ServerTimeUnixNs int64           `json:"server_time_unix_ns"`
	Bans             []BanRecord     `json:"bans,omitempty"`
	Allowlist        []string        `json:"allowlist,omitempty"`
	AllowlistUpdated bool            `json:"allowlist_updated,omitempty"`
	Upserts          []BanRecord     `json:"upserts,omitempty"`
	Removes          []RemovalRecord `json:"removes,omitempty"`
}

type Metrics struct {
	ActiveBans                   int64
	TrackedClients               int64
	OffenderHistories            int64
	EventsReceivedTotal          uint64
	BansIssuedTotal              uint64
	BansExpiredTotal             uint64
	UnbansTotal                  uint64
	AllowlistSkippedTotal        uint64
	WALBytes                     int64
	WALSyncErrorsTotal           uint64
	CompactionsTotal             uint64
	MemoryBytes                  uint64
	MemoryPressureEvictionsTotal uint64
	Epoch                        string
	Seq                          uint64
}

type AllowlistView struct {
	Static  []string `json:"static"`
	Dynamic []string `json:"dynamic"`
}

type exactBanKey struct {
	ip    ipkey.Key
	scope string
}

type banShard struct {
	mu    sync.RWMutex
	exact map[exactBanKey]*BanRecord
}

type cidrBanEntry struct {
	net *net.IPNet
	rec *BanRecord
}

type banEntryMeta struct {
	cidr    string
	scope   string
	net     *net.IPNet
	exact   bool
	key     ipkey.Key
	rec     *BanRecord
	version uint64
}

type strikeKey struct {
	cidr  string
	scope string
	rule  string
}

type strikeState struct {
	key        strikeKey
	count      int
	firstAtNs  int64
	lastAtNs   int64
	windowEnd  int64
	version    uint64
	singleElem *list.Element
}

type offenseKey struct {
	cidr  string
	scope string
}

type offenseState struct {
	rec     OffenseHistory
	version uint64
}

type changeEntry struct {
	seq              uint64
	atNs             int64
	upsert           *BanRecord
	removal          *RemovalRecord
	allowlistChanged bool
}

type batchRecord struct {
	id        string
	expiresAt int64
}

type Store struct {
	cfg             Config
	now             func() time.Time
	pressureFn      func() (uint64, uint64, bool)
	epoch           string
	staticAllowlist map[string]*net.IPNet
	staticSorted    []string

	shards    [shardCount]banShard
	cidrBans  atomic.Pointer[[]cidrBanEntry]
	allowNets atomic.Pointer[[]*net.IPNet]

	metaMu             sync.Mutex
	seq                uint64
	minRetainedSeq     uint64
	nextBanVersion     uint64
	nextStrikeVersion  uint64
	nextOffenseVersion uint64
	bans               map[string]*banEntryMeta
	banHeap          expiryHeap
	strikes          map[strikeKey]*strikeState
	strikeHeap       expiryHeap
	singleHitList    *list.List
	offenses         map[offenseKey]*offenseState
	offenseHeap      expiryHeap
	projectScopes    map[string]map[string]struct{}
	dynamicAllowlist map[string]*net.IPNet
	changeLog        []changeEntry
	seenBatches      map[string]int64
	batchHeap        expiryHeap
	notifyCh         chan struct{}
	wal              *walManager
	walBytes         atomic.Int64
	activeBans       atomic.Int64
	trackedClients   atomic.Int64
	offenderCount    atomic.Int64

	eventsReceivedTotal   atomic.Uint64
	bansIssuedTotal       atomic.Uint64
	bansExpiredTotal      atomic.Uint64
	unbansTotal           atomic.Uint64
	allowlistSkippedTotal atomic.Uint64
	walSyncErrorsTotal    atomic.Uint64
	compactionsTotal      atomic.Uint64
	pressureEvictions     atomic.Uint64

	stopCh       chan struct{}
	stopClose    sync.Once
	commitNotify chan struct{}
	stopOnce     sync.Once
	wg           sync.WaitGroup
}

func newEpoch() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err == nil {
		return hex.EncodeToString(b[:])
	}
	return fmt.Sprintf("%d", time.Now().UnixNano())
}

func banMapKey(cidr, scope string) string {
	return scope + "\x00" + cidr
}

func New(cfg Config) (*Store, error) {
	if cfg.ProgressiveMultiplier <= 0 {
		cfg.ProgressiveMultiplier = 2
	}
	if cfg.MaxBanTime < 0 {
		return nil, fmt.Errorf("%w: negative maxBanTime", ErrInvalidInput)
	}
	if cfg.OffenseHistoryTTL <= 0 {
		cfg.OffenseHistoryTTL = 24 * time.Hour
	}
	if cfg.IPv6BanPrefix <= 0 || cfg.IPv6BanPrefix > 128 {
		cfg.IPv6BanPrefix = 128
	}
	if cfg.GroupCommitInterval <= 0 {
		cfg.GroupCommitInterval = 50 * time.Millisecond
	}
	if cfg.SweepInterval <= 0 {
		cfg.SweepInterval = time.Second
	}
	if cfg.PressureCheckInterval <= 0 {
		cfg.PressureCheckInterval = 2 * time.Second
	}
	if cfg.ChangeLogRetention <= 0 {
		retention := cfg.OffenseHistoryTTL
		if retention < 10*time.Minute {
			retention = 10 * time.Minute
		}
		cfg.ChangeLogRetention = retention
	}
	if cfg.Now == nil {
		cfg.Now = time.Now
	}
	if cfg.PressureFn == nil {
		cfg.PressureFn = readCgroupMemory
	}

	s := &Store{
		cfg:              cfg,
		now:              cfg.Now,
		pressureFn:       cfg.PressureFn,
		epoch:            newEpoch(),
		staticAllowlist:  make(map[string]*net.IPNet, len(cfg.StaticAllowlist)),
		bans:             make(map[string]*banEntryMeta),
		strikes:          make(map[strikeKey]*strikeState),
		singleHitList:    list.New(),
		offenses:         make(map[offenseKey]*offenseState),
		projectScopes:    make(map[string]map[string]struct{}),
		dynamicAllowlist: make(map[string]*net.IPNet),
		seenBatches:      make(map[string]int64),
		notifyCh:         make(chan struct{}),
		stopCh:           make(chan struct{}),
		commitNotify:     make(chan struct{}, 1),
	}
	for i := range shardCount {
		s.shards[i].exact = make(map[exactBanKey]*BanRecord)
	}
	for _, n := range cfg.StaticAllowlist {
		cn := ipkey.CanonicalCIDR(n)
		if cn != nil {
			s.staticAllowlist[cn.String()] = cn
		}
	}
	s.staticSorted = sortedMapKeys(s.staticAllowlist)

	if cfg.DataDir != "" {
		wal, snap, entries, _, err := openWAL(cfg.DataDir)
		if err != nil {
			return nil, err
		}
		s.wal = wal
		if err := s.restoreLocked(snap, entries, s.now().UnixNano()); err != nil {
			_ = wal.close()
			return nil, err
		}
		s.walBytes.Store(wal.walBytes)
	}
	s.rebuildCIDRAndAllowlistLocked()
	s.minRetainedSeq = s.seq
	s.updateGaugesLocked()

	s.wg.Add(1)
	go s.backgroundLoop()
	return s, nil
}

func (s *Store) Epoch() string {
	return s.epoch
}

func (s *Store) Seq() uint64 {
	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	return s.seq
}

func (s *Store) BeginShutdown() {
	s.stopClose.Do(func() {
		close(s.stopCh)
	})
}

func (s *Store) Close() error {
	var err error
	s.stopOnce.Do(func() {
		s.BeginShutdown()
		s.wg.Wait()
		s.metaMu.Lock()
		defer s.metaMu.Unlock()
		if s.wal != nil {
			s.sweepExpiredLocked(s.now().UnixNano(), false)
			if cerr := s.compactLocked(); cerr != nil {
				err = cerr
			}
			if closeErr := s.wal.close(); closeErr != nil && err == nil {
				err = closeErr
			}
		}
	})
	return err
}

func (s *Store) backgroundLoop() {
	defer s.wg.Done()
	commitTicker := time.NewTicker(s.cfg.GroupCommitInterval)
	sweepTicker := time.NewTicker(s.cfg.SweepInterval)
	pressureTicker := time.NewTicker(s.cfg.PressureCheckInterval)
	defer commitTicker.Stop()
	defer sweepTicker.Stop()
	defer pressureTicker.Stop()

	for {
		select {
		case <-s.stopCh:
			return
		case <-commitTicker.C:
			s.flushWAL(false)
		case <-s.commitNotify:
			s.flushWAL(false)
		case <-sweepTicker.C:
			s.metaMu.Lock()
			s.sweepExpiredLocked(s.now().UnixNano(), true)
			s.updateGaugesLocked()
			s.metaMu.Unlock()
		case <-pressureTicker.C:
			s.checkMemoryPressure()
		}
	}
}

func (s *Store) flushWAL(forceCompact bool) {
	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	if s.wal == nil {
		return
	}
	if err := s.wal.flushSync(); err != nil {
		s.walSyncErrorsTotal.Add(1)
	}
	if forceCompact || s.wal.needsCompaction() {
		if err := s.compactLocked(); err != nil {
			s.walSyncErrorsTotal.Add(1)
		}
	}
	s.walBytes.Store(s.wal.walBytes)
}

func (s *Store) compactLocked() error {
	if s.wal == nil {
		return nil
	}
	snap := s.buildSnapshotLocked()
	if err := s.wal.compact(snap); err != nil {
		s.walSyncErrorsTotal.Add(1)
		return err
	}
	s.compactionsTotal.Add(1)
	s.walBytes.Store(s.wal.walBytes)
	return nil
}

func (s *Store) buildSnapshotLocked() snapshotState {
	bans := make([]BanRecord, 0, len(s.bans))
	for _, meta := range s.bans {
		bans = append(bans, *meta.rec)
	}
	offenses := make([]OffenseHistory, 0, len(s.offenses))
	for _, st := range s.offenses {
		offenses = append(offenses, st.rec)
	}
	allow := sortedMapKeys(s.dynamicAllowlist)
	return snapshotState{
		Epoch:     s.epoch,
		Seq:       s.seq,
		Bans:      bans,
		Offenses:  offenses,
		Allowlist: allow,
	}
}

func (s *Store) restoreLocked(snap *snapshotState, entries []walEntry, nowNs int64) error {
	snapSeq := uint64(0)
	if snap != nil {
		snapSeq = snap.Seq
		if snap.Seq > s.seq {
			s.seq = snap.Seq
		}
		for _, cidr := range snap.Allowlist {
			if n, err := ipkey.ParseCIDR(cidr, false); err == nil {
				s.dynamicAllowlist[n.String()] = n
			}
		}
		for _, off := range snap.Offenses {
			if off.ExpiresAtNs > nowNs {
				s.setOffenseLocked(off)
			}
		}
		for _, rec := range snap.Bans {
			if rec.ExpiresAtNs == 0 || rec.ExpiresAtNs > nowNs {
				s.putBanInternalLocked(rec, false)
			}
		}
	}
	for _, e := range entries {
		if e.Seq > 0 && e.Seq <= snapSeq {
			continue
		}
		if e.Seq > s.seq {
			s.seq = e.Seq
		}
		switch e.Op {
		case "ban":
			if e.Ban != nil && (e.Ban.ExpiresAtNs == 0 || e.Ban.ExpiresAtNs > nowNs) {
				s.putBanInternalLocked(*e.Ban, false)
			}
		case "unban":
			if e.Scope == "all" {
				s.removeBanAllScopesLocked(e.CIDR, e.ResetOffenses, false)
			} else {
				s.removeBanLocked(e.CIDR, e.Scope, e.ResetOffenses, false)
			}
		case "offense":
			if e.Offense != nil && e.Offense.ExpiresAtNs > nowNs {
				s.setOffenseLocked(*e.Offense)
			}
		case "allow_add":
			if n, err := ipkey.ParseCIDR(e.CIDR, false); err == nil {
				s.dynamicAllowlist[n.String()] = n
				s.removeOverlappingBansLocked(n, false)
			}
		case "allow_del":
			if n, err := ipkey.ParseCIDR(e.CIDR, false); err == nil {
				delete(s.dynamicAllowlist, n.String())
			}
		}
	}
	return nil
}

func (s *Store) Check(k ipkey.Key, scope string, nowNs int64) (*BanRecord, bool) {
	ip := k.IP()
	if allow := s.allowNets.Load(); allow != nil && ipkey.ContainsIP(*allow, ip) {
		return nil, false
	}
	var best *BanRecord
	shard := &s.shards[k.Shard(shardCount-1)]
	shard.mu.RLock()
	if rec := shard.exact[exactBanKey{ip: k, scope: "*"}]; rec != nil && isBanActive(rec, nowNs) {
		best = rec
	}
	if scope != "" && scope != "*" {
		if rec := shard.exact[exactBanKey{ip: k, scope: scope}]; rec != nil && isBanActive(rec, nowNs) {
			if best == nil || isStrongerBan(rec, best) {
				best = rec
			}
		}
	}
	shard.mu.RUnlock()

	if cidrs := s.cidrBans.Load(); cidrs != nil && len(*cidrs) > 0 {
		for _, entry := range *cidrs {
			if entry.rec.Scope != "*" && entry.rec.Scope != scope {
				continue
			}
			if !isBanActive(entry.rec, nowNs) {
				continue
			}
			if entry.net.Contains(ip) {
				if best == nil || isStrongerBan(entry.rec, best) {
					best = entry.rec
				}
			}
		}
	}
	if best == nil {
		return nil, false
	}
	cp := *best
	return &cp, true
}

func isBanActive(rec *BanRecord, nowNs int64) bool {
	return rec.ExpiresAtNs == 0 || nowNs < rec.ExpiresAtNs
}

func isStrongerBan(a, b *BanRecord) bool {
	if a.ExpiresAtNs == 0 && b.ExpiresAtNs != 0 {
		return true
	}
	if b.ExpiresAtNs == 0 && a.ExpiresAtNs != 0 {
		return false
	}
	return a.ExpiresAtNs > b.ExpiresAtNs
}

func (s *Store) IngestEvents(batchID string, events []EventInput) ([]BanRecord, []SkippedEvent, int, uint64) {
	nowNs := s.now().UnixNano()
	s.metaMu.Lock()
	defer s.metaMu.Unlock()

	s.sweepExpiredLocked(nowNs, true)
	if batchID != "" {
		if _, dup := s.seenBatches[batchID]; dup {
			return nil, nil, 0, s.seq
		}
		exp := addDurationNs(nowNs, s.cfg.ChangeLogRetention)
		s.seenBatches[batchID] = exp
		s.batchHeap.pushEntry(batchID, exp, 0)
	}

	var upserts []BanRecord
	var skipped []SkippedEvent
	rejected := 0
	mutatedWAL := false
	for _, ev := range events {
		s.eventsReceivedTotal.Add(1)
		k, ok := ipkey.Parse(ev.IP)
		if !ok {
			rejected++
			continue
		}
		banNet := ipkey.CanonicalBanNetwork(k, s.cfg.IPv6BanPrefix)
		rule := ev.Rule
		if rule == "" {
			rule = "scanner-path"
		}
		scope := ev.Scope
		if scope == "" || rule == "scanner-path" {
			scope = "*"
		}
		if s.isAllowlistedNetLocked(banNet) || s.isAllowlistedIPLocked(k.IP()) {
			s.allowlistSkippedTotal.Add(1)
			skipped = append(skipped, SkippedEvent{
				IP:     k.String(),
				CIDR:   banNet.String(),
				Scope:  scope,
				Reason: "allowlisted",
			})
			continue
		}
		count := ev.Count
		if count <= 0 {
			count = 1
		}
		threshold := ev.Threshold
		if threshold <= 0 {
			if rule == "scanner-path" {
				threshold = 2
			} else {
				threshold = 12
			}
		}
		var windowDur time.Duration
		if ev.WindowMs <= 0 {
			if rule == "scanner-path" {
				windowDur = 2 * time.Minute
			} else {
				windowDur = 10 * time.Minute
			}
		} else if ev.WindowMs > math.MaxInt64/int64(time.Millisecond) {
			windowDur = time.Duration(math.MaxInt64)
		} else {
			windowDur = time.Duration(ev.WindowMs) * time.Millisecond
		}
		var baseBan time.Duration
		if ev.BaseBanMs <= 0 {
			if rule == "scanner-path" {
				baseBan = time.Hour
			} else {
				baseBan = 15 * time.Minute
			}
		} else if ev.BaseBanMs > math.MaxInt64/int64(time.Millisecond) {
			baseBan = time.Duration(math.MaxInt64 / 2)
		} else {
			baseBan = time.Duration(ev.BaseBanMs) * time.Millisecond
		}
		eventTime := ev.LastAtNs
		if eventTime <= 0 {
			eventTime = nowNs
		}
		if eventTime > nowNs+int64(time.Minute) {
			eventTime = nowNs
		}

		cidr := banNet.String()
		if existing, exists := s.bans[banMapKey(cidr, scope)]; exists && isBanActive(existing.rec, nowNs) {
			continue
		}
		if scope != "*" {
			if existing, exists := s.bans[banMapKey(cidr, "*")]; exists && isBanActive(existing.rec, nowNs) {
				continue
			}
		}

		sk := strikeKey{cidr: cidr, scope: scope, rule: rule}
		st := s.strikes[sk]
		if st == nil || nowNs >= st.windowEnd {
			if st != nil {
				s.removeSingleHitElemLocked(st)
			}
			s.nextStrikeVersion++
			st = &strikeState{
				key:       sk,
				count:     count,
				firstAtNs: eventTime,
				lastAtNs:  eventTime,
				windowEnd: addDurationNs(eventTime, windowDur),
				version:   s.nextStrikeVersion,
			}
			if ev.FirstAtNs > 0 && ev.FirstAtNs < eventTime {
				st.firstAtNs = ev.FirstAtNs
			}
			s.strikes[sk] = st
			if st.count == 1 {
				st.singleElem = s.singleHitList.PushBack(sk)
			}
			s.strikeHeap.pushEntry(strikeMapKey(sk), st.windowEnd, st.version)
		} else {
			st.count += count
			if eventTime > st.lastAtNs {
				st.lastAtNs = eventTime
			}
			if st.count > 1 {
				s.removeSingleHitElemLocked(st)
			}
		}

		if st.count < threshold {
			continue
		}

		s.removeSingleHitElemLocked(st)
		delete(s.strikes, sk)

		rec, off := s.issueProgressiveBanLocked(cidr, scope, rule, "auto", "", baseBan, nowNs)
		upserts = append(upserts, rec)
		mutatedWAL = true
		if s.wal != nil {
			if err := s.wal.append(walEntry{Op: "offense", Seq: rec.Seq, Offense: &off}); err != nil {
				s.walSyncErrorsTotal.Add(1)
			}
			if err := s.wal.append(walEntry{Op: "ban", Seq: rec.Seq, Ban: &rec}); err != nil {
				s.walSyncErrorsTotal.Add(1)
			}
		}

		if s.cfg.CrossRoutePromoteScopes > 0 && scope != "*" {
			scopes := s.projectScopes[cidr]
			if len(scopes) >= s.cfg.CrossRoutePromoteScopes {
				if existingGlobal, hasGlobal := s.bans[banMapKey(cidr, "*")]; !hasGlobal || !isBanActive(existingGlobal.rec, nowNs) {
					maxExpiry := rec.ExpiresAtNs
					for sc := range scopes {
						if b, ok := s.bans[banMapKey(cidr, sc)]; ok && isStrongerExpiry(b.rec.ExpiresAtNs, maxExpiry) {
							maxExpiry = b.rec.ExpiresAtNs
						}
					}
					s.seq++
					globalRec := BanRecord{
						CIDR:         cidr,
						Scope:        "*",
						Rule:         "cross-route",
						Source:       "auto",
						Reason:       fmt.Sprintf("promoted after %d project scopes", len(scopes)),
						CreatedAtNs:  nowNs,
						ExpiresAtNs:  maxExpiry,
						OffenseCount: rec.OffenseCount,
						Seq:          s.seq,
					}
					s.putBanInternalLocked(globalRec, true)
					s.bansIssuedTotal.Add(1)
					upserts = append(upserts, globalRec)
					if s.wal != nil {
						if err := s.wal.append(walEntry{Op: "ban", Seq: globalRec.Seq, Ban: &globalRec}); err != nil {
							s.walSyncErrorsTotal.Add(1)
						}
					}
				}
			}
		}
	}

	if len(upserts) > 0 {
		s.rebuildCIDRAndAllowlistLocked()
		s.broadcastLocked()
	}
	if mutatedWAL && s.wal != nil {
		s.walBytes.Store(s.wal.walBytes)
		select {
		case s.commitNotify <- struct{}{}:
		default:
		}
	}
	s.updateGaugesLocked()
	return upserts, skipped, rejected, s.seq
}

func isStrongerExpiry(a, b int64) bool {
	if a == 0 {
		return b != 0
	}
	if b == 0 {
		return false
	}
	return a > b
}

func (s *Store) ManualBan(target, scope, reason string, duration time.Duration, permanent bool) (BanRecord, error) {
	n, err := ipkey.ParseCIDR(target, false)
	if err != nil {
		return BanRecord{}, fmt.Errorf("%w: %v", ErrInvalidInput, err)
	}
	if scope == "" {
		scope = "*"
	}
	if !permanent && duration <= 0 {
		return BanRecord{}, fmt.Errorf("%w: duration must be positive or permanent", ErrInvalidInput)
	}

	nowNs := s.now().UnixNano()
	expiresAt := int64(0)
	if !permanent {
		expiresAt = addDurationNs(nowNs, duration)
	}

	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	s.sweepExpiredLocked(nowNs, true)
	if s.isAllowlistedNetLocked(n) {
		return BanRecord{}, ErrAllowlisted
	}

	s.seq++
	rec := BanRecord{
		CIDR:         n.String(),
		Scope:        scope,
		Rule:         "manual",
		Source:       "manual",
		Reason:       reason,
		CreatedAtNs:  nowNs,
		ExpiresAtNs:  expiresAt,
		OffenseCount: 1,
		Seq:          s.seq,
	}
	s.putBanInternalLocked(rec, true)
	s.bansIssuedTotal.Add(1)
	s.rebuildCIDRAndAllowlistLocked()
	if s.wal != nil {
		if err := s.wal.append(walEntry{Op: "ban", Seq: rec.Seq, Ban: &rec}); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return BanRecord{}, err
		}
		if err := s.wal.flushSync(); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return BanRecord{}, err
		}
		if s.wal.needsCompaction() {
			if err := s.compactLocked(); err != nil {
				s.walSyncErrorsTotal.Add(1)
			}
		}
		s.walBytes.Store(s.wal.walBytes)
	}
	s.broadcastLocked()
	s.updateGaugesLocked()
	return rec, nil
}

func (s *Store) Unban(target, scope string, resetOffenses bool) (int, error) {
	n, err := ipkey.ParseCIDR(target, false)
	if err != nil {
		return 0, fmt.Errorf("%w: %v", ErrInvalidInput, err)
	}
	if scope == "" {
		scope = "*"
	}
	cidr := n.String()

	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	s.sweepExpiredLocked(s.now().UnixNano(), true)

	var removed int
	if scope == "all" {
		removed = s.removeBanAllScopesLocked(cidr, resetOffenses, true)
	} else {
		if s.removeBanLocked(cidr, scope, resetOffenses, true) {
			removed = 1
		}
	}
	if removed == 0 && !resetOffenses {
		return 0, nil
	}
	if removed == 0 && resetOffenses {
		s.seq++
	}
	s.rebuildCIDRAndAllowlistLocked()
	if s.wal != nil {
		if err := s.wal.append(walEntry{
			Op:            "unban",
			Seq:           s.seq,
			CIDR:          cidr,
			Scope:         scope,
			ResetOffenses: resetOffenses,
		}); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return removed, err
		}
		if err := s.wal.flushSync(); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return removed, err
		}
		s.walBytes.Store(s.wal.walBytes)
	}
	s.unbansTotal.Add(uint64(removed))
	s.broadcastLocked()
	s.updateGaugesLocked()
	return removed, nil
}

func (s *Store) ListAllowlist() AllowlistView {
	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	return AllowlistView{
		Static:  append([]string(nil), s.staticSorted...),
		Dynamic: sortedMapKeys(s.dynamicAllowlist),
	}
}

func (s *Store) AddAllowlist(cidr string) (string, int, error) {
	n, err := ipkey.ParseCIDR(cidr, false)
	if err != nil {
		return "", 0, fmt.Errorf("%w: %v", ErrInvalidInput, err)
	}
	canonical := n.String()

	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	s.sweepExpiredLocked(s.now().UnixNano(), true)

	s.dynamicAllowlist[canonical] = n
	removed := s.removeOverlappingBansLocked(n, true)
	s.seq++
	seq := s.seq
	s.changeLog = append(s.changeLog, changeEntry{
		seq:              seq,
		atNs:             s.now().UnixNano(),
		allowlistChanged: true,
	})
	s.rebuildCIDRAndAllowlistLocked()
	if s.wal != nil {
		if err := s.wal.append(walEntry{Op: "allow_add", Seq: seq, CIDR: canonical}); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return "", 0, err
		}
		if err := s.wal.flushSync(); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return "", 0, err
		}
		s.walBytes.Store(s.wal.walBytes)
	}
	s.broadcastLocked()
	s.updateGaugesLocked()
	return canonical, removed, nil
}

func (s *Store) DeleteAllowlist(cidr string) error {
	n, err := ipkey.ParseCIDR(cidr, false)
	if err != nil {
		return fmt.Errorf("%w: %v", ErrInvalidInput, err)
	}
	canonical := n.String()

	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	if _, isStatic := s.staticAllowlist[canonical]; isStatic {
		return ErrStaticAllowlist
	}
	if _, exists := s.dynamicAllowlist[canonical]; !exists {
		return ErrNotFound
	}
	delete(s.dynamicAllowlist, canonical)
	s.seq++
	seq := s.seq
	s.changeLog = append(s.changeLog, changeEntry{
		seq:              seq,
		atNs:             s.now().UnixNano(),
		allowlistChanged: true,
	})
	s.rebuildCIDRAndAllowlistLocked()
	if s.wal != nil {
		if err := s.wal.append(walEntry{Op: "allow_del", Seq: seq, CIDR: canonical}); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return err
		}
		if err := s.wal.flushSync(); err != nil {
			s.walSyncErrorsTotal.Add(1)
			return err
		}
		s.walBytes.Store(s.wal.walBytes)
	}
	s.broadcastLocked()
	return nil
}

func (s *Store) ListBans(scope string, includeExpired bool) ([]BanRecord, uint64) {
	nowNs := s.now().UnixNano()
	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	if !includeExpired {
		s.sweepExpiredLocked(nowNs, true)
	}
	out := make([]BanRecord, 0, len(s.bans))
	for _, meta := range s.bans {
		if scope != "" && meta.scope != scope {
			continue
		}
		if !includeExpired && !isBanActive(meta.rec, nowNs) {
			continue
		}
		out = append(out, *meta.rec)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Scope != out[j].Scope {
			return out[i].Scope < out[j].Scope
		}
		return out[i].CIDR < out[j].CIDR
	})
	return out, s.seq
}

func (s *Store) Sync(ctx context.Context, epoch string, sinceSeq uint64, wait time.Duration) SyncResponse {
	if wait < 0 {
		wait = 0
	}
	var deadline time.Time
	if wait > 0 {
		deadline = time.Now().Add(wait)
	}

	for {
		s.metaMu.Lock()
		nowNs := s.now().UnixNano()
		s.sweepExpiredLocked(nowNs, true)

		if epoch == "" || epoch != s.epoch || sinceSeq < s.minRetainedSeq || sinceSeq > s.seq {
			resp := s.snapshotResponseLocked(nowNs)
			s.metaMu.Unlock()
			return resp
		}

		if sinceSeq < s.seq {
			upserts := make([]BanRecord, 0)
			removes := make([]RemovalRecord, 0)
			allowlistUpdated := false
			for _, ch := range s.changeLog {
				if ch.seq <= sinceSeq {
					continue
				}
				if ch.upsert != nil {
					upserts = append(upserts, *ch.upsert)
				}
				if ch.removal != nil {
					removes = append(removes, *ch.removal)
				}
				if ch.allowlistChanged {
					allowlistUpdated = true
				}
			}
			resp := SyncResponse{
				Mode:             "delta",
				Epoch:            s.epoch,
				Seq:              s.seq,
				ServerTimeUnixNs: nowNs,
				AllowlistUpdated: allowlistUpdated,
				Upserts:          upserts,
				Removes:          removes,
			}
			if allowlistUpdated {
				resp.Allowlist = s.combinedAllowlistStringsLocked()
			}
			s.metaMu.Unlock()
			return resp
		}

		notify := s.notifyCh
		s.metaMu.Unlock()

		if wait == 0 {
			return SyncResponse{
				Mode:             "delta",
				Epoch:            s.epoch,
				Seq:              sinceSeq,
				ServerTimeUnixNs: nowNs,
			}
		}
		remaining := time.Until(deadline)
		if remaining <= 0 {
			return SyncResponse{
				Mode:             "delta",
				Epoch:            s.epoch,
				Seq:              sinceSeq,
				ServerTimeUnixNs: s.now().UnixNano(),
			}
		}
		timer := time.NewTimer(remaining)
		select {
		case <-notify:
			timer.Stop()
		case <-timer.C:
			return SyncResponse{
				Mode:             "delta",
				Epoch:            s.epoch,
				Seq:              sinceSeq,
				ServerTimeUnixNs: s.now().UnixNano(),
			}
		case <-ctx.Done():
			timer.Stop()
			return SyncResponse{
				Mode:             "delta",
				Epoch:            s.epoch,
				Seq:              sinceSeq,
				ServerTimeUnixNs: s.now().UnixNano(),
			}
		case <-s.stopCh:
			timer.Stop()
			return SyncResponse{
				Mode:             "delta",
				Epoch:            s.epoch,
				Seq:              sinceSeq,
				ServerTimeUnixNs: s.now().UnixNano(),
			}
		}
	}
}

func (s *Store) snapshotResponseLocked(nowNs int64) SyncResponse {
	bans := make([]BanRecord, 0, len(s.bans))
	for _, meta := range s.bans {
		if isBanActive(meta.rec, nowNs) {
			bans = append(bans, *meta.rec)
		}
	}
	allow := s.combinedAllowlistStringsLocked()
	return SyncResponse{
		Mode:             "snapshot",
		Epoch:            s.epoch,
		Seq:              s.seq,
		ServerTimeUnixNs: nowNs,
		Bans:             bans,
		Allowlist:        allow,
	}
}

func (s *Store) Metrics() Metrics {
	var memBytes uint64
	if used, _, ok := s.pressureFn(); ok && used > 0 {
		memBytes = used
	} else {
		var ms runtime.MemStats
		runtime.ReadMemStats(&ms)
		memBytes = ms.Sys
	}
	return Metrics{
		ActiveBans:                   s.activeBans.Load(),
		TrackedClients:               s.trackedClients.Load(),
		OffenderHistories:            s.offenderCount.Load(),
		EventsReceivedTotal:          s.eventsReceivedTotal.Load(),
		BansIssuedTotal:              s.bansIssuedTotal.Load(),
		BansExpiredTotal:             s.bansExpiredTotal.Load(),
		UnbansTotal:                  s.unbansTotal.Load(),
		AllowlistSkippedTotal:        s.allowlistSkippedTotal.Load(),
		WALBytes:                     s.walBytes.Load(),
		WALSyncErrorsTotal:           s.walSyncErrorsTotal.Load(),
		CompactionsTotal:             s.compactionsTotal.Load(),
		MemoryBytes:                  memBytes,
		MemoryPressureEvictionsTotal: s.pressureEvictions.Load(),
		Epoch:                        s.epoch,
		Seq:                          s.Seq(),
	}
}

func (s *Store) issueProgressiveBanLocked(cidr, scope, rule, source, reason string, baseBan time.Duration, nowNs int64) (BanRecord, OffenseHistory) {
	ok := offenseKey{cidr: cidr, scope: scope}
	count := 1
	if existing, exists := s.offenses[ok]; exists && nowNs < existing.rec.ExpiresAtNs {
		count = existing.rec.Count + 1
	}
	duration := computeProgressiveDuration(baseBan, s.cfg.ProgressiveMultiplier, count, s.cfg.MaxBanTime)
	expiresAt := addDurationNs(nowNs, duration)

	s.seq++
	rec := BanRecord{
		CIDR:         cidr,
		Scope:        scope,
		Rule:         rule,
		Source:       source,
		Reason:       reason,
		CreatedAtNs:  nowNs,
		ExpiresAtNs:  expiresAt,
		OffenseCount: count,
		Seq:          s.seq,
	}
	s.putBanInternalLocked(rec, true)
	s.bansIssuedTotal.Add(1)

	off := OffenseHistory{
		CIDR:        cidr,
		Scope:       scope,
		Count:       count,
		LastBanAtNs: nowNs,
		ExpiresAtNs: addDurationNs(expiresAt, s.cfg.OffenseHistoryTTL),
	}
	s.setOffenseLocked(off)
	return rec, off
}

func addDurationNs(baseNs int64, d time.Duration) int64 {
	if d <= 0 {
		return baseNs
	}
	add := d.Nanoseconds()
	if baseNs > math.MaxInt64-add {
		return math.MaxInt64
	}
	return baseNs + add
}

func computeProgressiveDuration(base time.Duration, mult float64, count int, maxBan time.Duration) time.Duration {
	if count <= 1 || mult <= 1 {
		if maxBan > 0 && base > maxBan {
			return maxBan
		}
		return base
	}
	scaled := float64(base) * math.Pow(mult, float64(count-1))
	maxFloat := float64(math.MaxInt64 / 2)
	if math.IsInf(scaled, 0) || math.IsNaN(scaled) || scaled > maxFloat {
		if maxBan > 0 {
			return maxBan
		}
		return time.Duration(math.MaxInt64 / 2)
	}
	dur := time.Duration(scaled)
	if maxBan > 0 && dur > maxBan {
		return maxBan
	}
	return dur
}

func (s *Store) putBanInternalLocked(rec BanRecord, recordChange bool) {
	n, err := ipkey.ParseCIDR(rec.CIDR, false)
	if err != nil {
		return
	}
	rec.CIDR = n.String()
	cp := rec
	mkey := banMapKey(rec.CIDR, rec.Scope)
	s.nextBanVersion++
	version := s.nextBanVersion
	exactKey, isExact := ipkey.IsExactHost(n)
	meta := &banEntryMeta{
		cidr:    rec.CIDR,
		scope:   rec.Scope,
		net:     n,
		exact:   isExact,
		key:     exactKey,
		rec:     &cp,
		version: version,
	}
	s.bans[mkey] = meta
	if isExact {
		shard := &s.shards[exactKey.Shard(shardCount-1)]
		shard.mu.Lock()
		shard.exact[exactBanKey{ip: exactKey, scope: rec.Scope}] = &cp
		shard.mu.Unlock()
	}
	if rec.ExpiresAtNs > 0 {
		s.banHeap.pushEntry(mkey, rec.ExpiresAtNs, version)
	}
	if rec.Scope != "*" && rec.Source == "auto" {
		scopes := s.projectScopes[rec.CIDR]
		if scopes == nil {
			scopes = make(map[string]struct{})
			s.projectScopes[rec.CIDR] = scopes
		}
		scopes[rec.Scope] = struct{}{}
	}
	if recordChange {
		s.changeLog = append(s.changeLog, changeEntry{
			seq:    rec.Seq,
			atNs:   rec.CreatedAtNs,
			upsert: &cp,
		})
	}
}

func (s *Store) removeBanLocked(cidr, scope string, resetOffenses bool, emitRemoval bool) bool {
	if resetOffenses {
		delete(s.offenses, offenseKey{cidr: cidr, scope: scope})
	}
	mkey := banMapKey(cidr, scope)
	meta, exists := s.bans[mkey]
	if !exists {
		return false
	}
	delete(s.bans, mkey)
	if meta.exact {
		shard := &s.shards[meta.key.Shard(shardCount-1)]
		shard.mu.Lock()
		delete(shard.exact, exactBanKey{ip: meta.key, scope: scope})
		shard.mu.Unlock()
	}
	if scopes := s.projectScopes[cidr]; scopes != nil {
		delete(scopes, scope)
		if len(scopes) == 0 {
			delete(s.projectScopes, cidr)
		}
	}
	if emitRemoval {
		s.seq++
		rem := RemovalRecord{CIDR: cidr, Scope: scope, Seq: s.seq}
		s.changeLog = append(s.changeLog, changeEntry{
			seq:     rem.Seq,
			atNs:    s.now().UnixNano(),
			removal: &rem,
		})
	}
	return true
}

func (s *Store) removeBanAllScopesLocked(cidr string, resetOffenses bool, emitRemoval bool) int {
	var matching []string
	for _, meta := range s.bans {
		if meta.cidr == cidr {
			matching = append(matching, meta.scope)
		}
	}
	removed := 0
	for _, sc := range matching {
		if s.removeBanLocked(cidr, sc, resetOffenses, emitRemoval) {
			removed++
		}
	}
	if resetOffenses {
		for ok := range s.offenses {
			if ok.cidr == cidr {
				delete(s.offenses, ok)
			}
		}
	}
	return removed
}

func (s *Store) removeOverlappingBansLocked(allowNet *net.IPNet, emitRemoval bool) int {
	var targets [][2]string
	for _, meta := range s.bans {
		if ipkey.NetworksOverlap(allowNet, meta.net) {
			targets = append(targets, [2]string{meta.cidr, meta.scope})
		}
	}
	removed := 0
	for _, pair := range targets {
		if s.removeBanLocked(pair[0], pair[1], false, emitRemoval) {
			removed++
		}
	}
	return removed
}

func (s *Store) setOffenseLocked(off OffenseHistory) {
	ok := offenseKey{cidr: off.CIDR, scope: off.Scope}
	s.nextOffenseVersion++
	version := s.nextOffenseVersion
	s.offenses[ok] = &offenseState{rec: off, version: version}
	s.offenseHeap.pushEntry(offenseMapKey(ok), off.ExpiresAtNs, version)
}

func (s *Store) sweepExpiredLocked(nowNs int64, emitRemoval bool) {
	removedCIDRBan := false
	for {
		item := s.banHeap.peek()
		if item == nil || item.expiresAt > nowNs {
			break
		}
		s.banHeap.popEntry()
		meta, exists := s.bans[item.key]
		if !exists || meta.version != item.version || meta.rec.ExpiresAtNs == 0 {
			continue
		}
		if !meta.exact {
			removedCIDRBan = true
		}
		s.removeBanLocked(meta.cidr, meta.scope, false, emitRemoval)
		s.bansExpiredTotal.Add(1)
	}
	if removedCIDRBan {
		s.rebuildCIDRAndAllowlistLocked()
	}

	for {
		item := s.strikeHeap.peek()
		if item == nil || item.expiresAt > nowNs {
			break
		}
		s.strikeHeap.popEntry()
		sk, ok := splitStrikeMapKey(item.key)
		if !ok {
			continue
		}
		st, exists := s.strikes[sk]
		if !exists || st.version != item.version {
			continue
		}
		s.removeSingleHitElemLocked(st)
		delete(s.strikes, sk)
	}

	for {
		item := s.offenseHeap.peek()
		if item == nil || item.expiresAt > nowNs {
			break
		}
		s.offenseHeap.popEntry()
		ok, valid := splitOffenseMapKey(item.key)
		if !valid {
			continue
		}
		st, exists := s.offenses[ok]
		if !exists || st.version != item.version {
			continue
		}
		delete(s.offenses, ok)
	}

	for {
		item := s.batchHeap.peek()
		if item == nil || item.expiresAt > nowNs {
			break
		}
		s.batchHeap.popEntry()
		if exp, exists := s.seenBatches[item.key]; exists && exp <= nowNs {
			delete(s.seenBatches, item.key)
		}
	}

	cutoff := nowNs - s.cfg.ChangeLogRetention.Nanoseconds()
	prune := 0
	for prune < len(s.changeLog) && s.changeLog[prune].atNs < cutoff {
		s.minRetainedSeq = s.changeLog[prune].seq
		prune++
	}
	if prune > 0 {
		remaining := make([]changeEntry, len(s.changeLog)-prune)
		copy(remaining, s.changeLog[prune:])
		s.changeLog = remaining
	}
}

func (s *Store) checkMemoryPressure() {
	used, limit, ok := s.pressureFn()
	if !ok || limit == 0 || float64(used) < float64(limit)*0.85 {
		return
	}
	s.metaMu.Lock()
	defer s.metaMu.Unlock()
	s.sweepExpiredLocked(s.now().UnixNano(), true)
	shed := 0
	for s.singleHitList.Len() > 0 {
		front := s.singleHitList.Front()
		sk := front.Value.(strikeKey)
		s.singleHitList.Remove(front)
		if st, exists := s.strikes[sk]; exists && st.count == 1 {
			st.singleElem = nil
			delete(s.strikes, sk)
			shed++
		}
		if shed%1024 == 0 {
			if u, l, valid := s.pressureFn(); !valid || l == 0 || float64(u) < float64(l)*0.85 {
				break
			}
		}
	}
	if shed > 0 {
		s.pressureEvictions.Add(uint64(shed))
	}
	if len(s.changeLog) > 0 {
		if u, l, valid := s.pressureFn(); valid && l > 0 && float64(u) >= float64(l)*0.85 {
			s.minRetainedSeq = s.changeLog[len(s.changeLog)-1].seq
			s.changeLog = nil
		}
	}
	s.updateGaugesLocked()
}

func (s *Store) removeSingleHitElemLocked(st *strikeState) {
	if st.singleElem != nil {
		s.singleHitList.Remove(st.singleElem)
		st.singleElem = nil
	}
}

func (s *Store) rebuildCIDRAndAllowlistLocked() {
	var cidrs []cidrBanEntry
	for _, meta := range s.bans {
		if !meta.exact {
			cidrs = append(cidrs, cidrBanEntry{net: meta.net, rec: meta.rec})
		}
	}
	s.cidrBans.Store(&cidrs)

	allow := make([]*net.IPNet, 0, len(s.staticAllowlist)+len(s.dynamicAllowlist))
	for _, n := range s.staticAllowlist {
		allow = append(allow, n)
	}
	for _, n := range s.dynamicAllowlist {
		allow = append(allow, n)
	}
	s.allowNets.Store(&allow)
}

func (s *Store) combinedAllowlistStringsLocked() []string {
	merged := make(map[string]struct{}, len(s.staticAllowlist)+len(s.dynamicAllowlist))
	for k := range s.staticAllowlist {
		merged[k] = struct{}{}
	}
	for k := range s.dynamicAllowlist {
		merged[k] = struct{}{}
	}
	out := make([]string, 0, len(merged))
	for k := range merged {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func (s *Store) isAllowlistedNetLocked(candidate *net.IPNet) bool {
	for _, n := range s.staticAllowlist {
		if ipkey.NetworksOverlap(n, candidate) && containsSubnet(n, candidate) {
			return true
		}
	}
	for _, n := range s.dynamicAllowlist {
		if ipkey.NetworksOverlap(n, candidate) && containsSubnet(n, candidate) {
			return true
		}
	}
	return false
}

func (s *Store) isAllowlistedIPLocked(ip net.IP) bool {
	if ip == nil {
		return false
	}
	if v4 := ip.To4(); v4 != nil {
		ip = v4
	}
	for _, n := range s.staticAllowlist {
		if n.Contains(ip) {
			return true
		}
	}
	for _, n := range s.dynamicAllowlist {
		if n.Contains(ip) {
			return true
		}
	}
	return false
}

func containsSubnet(outer, inner *net.IPNet) bool {
	oOnes, oBits := outer.Mask.Size()
	iOnes, iBits := inner.Mask.Size()
	return oBits == iBits && oOnes <= iOnes && outer.Contains(inner.IP)
}

func (s *Store) broadcastLocked() {
	close(s.notifyCh)
	s.notifyCh = make(chan struct{})
}

func (s *Store) updateGaugesLocked() {
	s.activeBans.Store(int64(len(s.bans)))
	s.trackedClients.Store(int64(len(s.strikes)))
	s.offenderCount.Store(int64(len(s.offenses)))
}

func sortedMapKeys[V any](m map[string]V) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func strikeMapKey(k strikeKey) string {
	return k.scope + "\x00" + k.rule + "\x00" + k.cidr
}

func splitStrikeMapKey(s string) (strikeKey, bool) {
	p1 := indexByte(s, 0)
	if p1 < 0 {
		return strikeKey{}, false
	}
	rest := s[p1+1:]
	p2 := indexByte(rest, 0)
	if p2 < 0 {
		return strikeKey{}, false
	}
	return strikeKey{scope: s[:p1], rule: rest[:p2], cidr: rest[p2+1:]}, true
}

func offenseMapKey(k offenseKey) string {
	return k.scope + "\x00" + k.cidr
}

func splitOffenseMapKey(s string) (offenseKey, bool) {
	p := indexByte(s, 0)
	if p < 0 {
		return offenseKey{}, false
	}
	return offenseKey{scope: s[:p], cidr: s[p+1:]}, true
}

func indexByte(s string, b byte) int {
	for i := range len(s) {
		if s[i] == b {
			return i
		}
	}
	return -1
}
