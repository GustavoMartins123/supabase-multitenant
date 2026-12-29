package supabaseguard

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const stateShardCount = 64

type exactBanKey struct {
	ip    ipKey
	scope string
}

type banEntry struct {
	cidr         string
	scope        string
	rule         string
	source       string
	expiresAtNs  int64
	offenseCount int
	seq          uint64
	localPending bool
	localBatch   uint64
	net          *net.IPNet
	exact        bool
	exactKey     ipKey
}

type cidrBan struct {
	net *net.IPNet
	ban banEntry
}

type banShard struct {
	mu    sync.RWMutex
	exact map[exactBanKey]banEntry
}

type strikeKey struct {
	cidr  string
	scope string
	rule  string
}

type strikeWindow struct {
	count     int
	firstAtNs int64
	lastAtNs  int64
	windowEnd int64
}

type offenseKey struct {
	cidr  string
	scope string
}

type offenseRecord struct {
	count     int
	expiresAt int64
}

type pendingEvent struct {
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

type wireBan struct {
	CIDR         string `json:"cidr"`
	Scope        string `json:"scope"`
	Rule         string `json:"rule"`
	Source       string `json:"source"`
	ExpiresAtNs  int64  `json:"expires_at_ns"`
	OffenseCount int    `json:"offense_count"`
	Seq          uint64 `json:"seq"`
}

type wireRemoval struct {
	CIDR  string `json:"cidr"`
	Scope string `json:"scope"`
	Seq   uint64 `json:"seq"`
}

type wireSyncResponse struct {
	Mode             string        `json:"mode"`
	Epoch            string        `json:"epoch"`
	Seq              uint64        `json:"seq"`
	ServerTimeUnixNs int64         `json:"server_time_unix_ns"`
	Bans             []wireBan     `json:"bans"`
	Allowlist        []string      `json:"allowlist"`
	AllowlistUpdated bool          `json:"allowlist_updated"`
	Upserts          []wireBan     `json:"upserts"`
	Removes          []wireRemoval `json:"removes"`
}

type wireSkippedEvent struct {
	IP     string `json:"ip"`
	CIDR   string `json:"cidr"`
	Scope  string `json:"scope"`
	Reason string `json:"reason"`
}

type wireEventsResponse struct {
	Epoch    string             `json:"epoch"`
	Seq      uint64             `json:"seq"`
	Upserts  []wireBan          `json:"upserts"`
	Skipped  []wireSkippedEvent `json:"skipped"`
	Rejected int                `json:"rejected"`
}

type hubOptions struct {
	endpoint              string
	daemonSocket          string
	daemonURL             string
	daemonToken           string
	syncInterval          time.Duration
	cleanupInterval       time.Duration
	logInterval           time.Duration
	progressiveMultiplier float64
	maxBanTime            time.Duration
	offenseHistoryTTL     time.Duration
	now                   func() time.Time
}

type logBucket struct {
	action     string
	scope      string
	profile    string
	ip         string
	rule       string
	name       string
	lastAt     time.Time
	suppressed int
}

type guardHub struct {
	endpoint              string
	remote                bool
	baseURL               string
	token                 string
	client                *http.Client
	syncInterval          time.Duration
	cleanupInterval       time.Duration
	logInterval           time.Duration
	progressiveMultiplier float64
	maxBanTime            time.Duration
	offenseHistoryTTL     time.Duration
	now                   func() time.Time

	shards      [stateShardCount]banShard
	cidrBans    atomic.Value
	allowlist   atomic.Value
	trackedHits int64

	mu       sync.Mutex
	epoch    string
	seq      uint64
	bans     map[string]banEntry
	strikes  map[strikeKey]*strikeWindow
	offenses map[offenseKey]offenseRecord
	pending  map[strikeKey]*pendingEvent

	logMu      sync.Mutex
	logBuckets map[string]*logBucket

	batchPrefix string
	batchSeq    uint64
	flushNotify chan struct{}
	ctx         context.Context
	cancel      context.CancelFunc
	refs        int
	started     bool
	wg          sync.WaitGroup
}

var (
	hubRegistryMu sync.Mutex
	hubRegistry   = make(map[string]*guardHub)
)

func acquireHub(opts hubOptions) *guardHub {
	if opts.endpoint == "" {
		return newGuardHub(opts, false)
	}
	hubRegistryMu.Lock()
	defer hubRegistryMu.Unlock()
	if existing, ok := hubRegistry[opts.endpoint]; ok {
		existing.refs++
		return existing
	}
	h := newGuardHub(opts, true)
	h.refs = 1
	hubRegistry[opts.endpoint] = h
	return h
}

func releaseHub(h *guardHub) {
	if h == nil {
		return
	}
	if !h.remote {
		h.cancel()
		h.wg.Wait()
		return
	}
	hubRegistryMu.Lock()
	h.refs--
	shouldStop := h.refs <= 0
	if shouldStop {
		delete(hubRegistry, h.endpoint)
	}
	hubRegistryMu.Unlock()
	if shouldStop {
		h.cancel()
		h.wg.Wait()
	}
}

func newGuardHub(opts hubOptions, remote bool) *guardHub {
	ctx, cancel := context.WithCancel(context.Background())
	nowFn := opts.now
	if nowFn == nil {
		nowFn = time.Now
	}
	h := &guardHub{
		endpoint:              opts.endpoint,
		remote:                remote,
		token:                 opts.daemonToken,
		syncInterval:          opts.syncInterval,
		cleanupInterval:       opts.cleanupInterval,
		logInterval:           opts.logInterval,
		progressiveMultiplier: opts.progressiveMultiplier,
		maxBanTime:            opts.maxBanTime,
		offenseHistoryTTL:     opts.offenseHistoryTTL,
		now:                   nowFn,
		bans:                  make(map[string]banEntry),
		strikes:               make(map[strikeKey]*strikeWindow),
		offenses:              make(map[offenseKey]offenseRecord),
		pending:               make(map[strikeKey]*pendingEvent),
		logBuckets:            make(map[string]*logBucket),
		batchPrefix:           randomHexPrefix(),
		flushNotify:           make(chan struct{}, 1),
		ctx:                   ctx,
		cancel:                cancel,
	}
	for i := 0; i < stateShardCount; i++ {
		h.shards[i].exact = make(map[exactBanKey]banEntry)
	}
	h.cidrBans.Store([]cidrBan(nil))
	h.allowlist.Store([]*net.IPNet(nil))

	if remote {
		if opts.daemonSocket != "" {
			sockPath := opts.daemonSocket
			h.baseURL = "http://unix"
			tr := &http.Transport{
				MaxIdleConns:        16,
				MaxIdleConnsPerHost: 16,
				IdleConnTimeout:     90 * time.Second,
				DisableKeepAlives:   false,
				DialContext: func(dctx context.Context, _, _ string) (net.Conn, error) {
					var d net.Dialer
					return d.DialContext(dctx, "unix", sockPath)
				},
			}
			h.client = &http.Client{Transport: tr}
		} else {
			h.baseURL = strings.TrimRight(opts.daemonURL, "/")
			tr := &http.Transport{
				MaxIdleConns:        16,
				MaxIdleConnsPerHost: 16,
				IdleConnTimeout:     90 * time.Second,
				DisableKeepAlives:   false,
			}
			h.client = &http.Client{Transport: tr}
		}
		h.startLoops()
	}
	return h
}

func (h *guardHub) ensureLocalSweeper() {
	h.mu.Lock()
	if h.started {
		h.mu.Unlock()
		return
	}
	h.started = true
	h.wg.Add(1)
	h.mu.Unlock()
	go h.sweepLoop()
}

func (h *guardHub) startLoops() {
	h.mu.Lock()
	if h.started {
		h.mu.Unlock()
		return
	}
	h.started = true
	h.wg.Add(4)
	h.mu.Unlock()
	go h.syncLoop()
	go h.flushLoop()
	go h.sweepLoop()
	go h.logFlushLoop()
}

func (h *guardHub) isAllowlisted(ip net.IP) bool {
	nets, ok := h.allowlist.Load().([]*net.IPNet)
	if !ok || len(nets) == 0 {
		return false
	}
	return containsIP(nets, ip)
}

func (h *guardHub) activeBan(k ipKey, scope string, nowNs int64) (banEntry, bool) {
	var best banEntry
	found := false

	shard := &h.shards[k.shard(stateShardCount-1)]
	shard.mu.RLock()
	if e, ok := shard.exact[exactBanKey{ip: k, scope: "*"}]; ok && isActiveEntry(e, nowNs) {
		best = e
		found = true
	}
	if scope != "" && scope != "*" {
		if e, ok := shard.exact[exactBanKey{ip: k, scope: scope}]; ok && isActiveEntry(e, nowNs) {
			if !found || isStrongerEntry(e, best) {
				best = e
				found = true
			}
		}
	}
	shard.mu.RUnlock()

	if cidrs, ok := h.cidrBans.Load().([]cidrBan); ok && len(cidrs) > 0 {
		ip := k.toIP()
		for i := 0; i < len(cidrs); i++ {
			cb := cidrs[i]
			if cb.ban.scope != "*" && cb.ban.scope != scope {
				continue
			}
			if !isActiveEntry(cb.ban, nowNs) {
				continue
			}
			if cb.net.Contains(ip) {
				if !found || isStrongerEntry(cb.ban, best) {
					best = cb.ban
					found = true
				}
			}
		}
	}
	return best, found
}

func (h *guardHub) recordHit(k ipKey, banNet *net.IPNet, scope string, p policy, status int, now time.Time, queueRemote bool) (int, int64, int, bool) {
	nowNs := now.UnixNano()
	cidr := banNet.String()

	h.mu.Lock()
	defer h.mu.Unlock()

	if cur, exists := h.bans[banKey(cidr, scope)]; exists && isActiveEntry(cur, nowNs) {
		return 0, cur.expiresAtNs, cur.offenseCount, false
	}
	if scope != "*" {
		if cur, exists := h.bans[banKey(cidr, "*")]; exists && isActiveEntry(cur, nowNs) {
			return 0, cur.expiresAtNs, cur.offenseCount, false
		}
	}

	sk := strikeKey{cidr: cidr, scope: scope, rule: p.name}
	if queueRemote && h.remote {
		ev := h.pending[sk]
		if ev == nil {
			h.pending[sk] = &pendingEvent{
				IP:        k.String(),
				Scope:     scope,
				Rule:      p.name,
				Count:     1,
				FirstAtNs: nowNs,
				LastAtNs:  nowNs,
				Status:    status,
				Threshold: p.threshold,
				WindowMs:  durationMs(p.window),
				BaseBanMs: durationMs(p.banTime),
			}
		} else {
			ev.Count++
			if nowNs < ev.FirstAtNs {
				ev.FirstAtNs = nowNs
			}
			if nowNs > ev.LastAtNs {
				ev.LastAtNs = nowNs
			}
			ev.Status = status
		}
	}

	st := h.strikes[sk]
	if st == nil || nowNs >= st.windowEnd {
		st = &strikeWindow{
			count:     1,
			firstAtNs: nowNs,
			lastAtNs:  nowNs,
			windowEnd: nowNs + p.window.Nanoseconds(),
		}
		h.strikes[sk] = st
		atomic.StoreInt64(&h.trackedHits, int64(len(h.strikes)))
	} else {
		st.count++
		st.lastAtNs = nowNs
	}

	score := st.count
	if score < p.threshold {
		return score, 0, 0, false
	}

	delete(h.strikes, sk)
	atomic.StoreInt64(&h.trackedHits, int64(len(h.strikes)))

	okKey := offenseKey{cidr: cidr, scope: scope}
	offCount := 1
	if prev, exists := h.offenses[okKey]; exists && nowNs < prev.expiresAt {
		offCount = prev.count + 1
	}
	dur := computeProgressiveDuration(p.banTime, h.progressiveMultiplier, offCount, h.maxBanTime)
	expiresAtNs := nowNs + dur.Nanoseconds()
	h.offenses[okKey] = offenseRecord{
		count:     offCount,
		expiresAt: expiresAtNs + h.offenseHistoryTTL.Nanoseconds(),
	}

	ek, isExact := exactHostKey(banNet)
	localPending := queueRemote && h.remote
	localBatch := uint64(0)
	if localPending {
		localBatch = h.batchSeq + 1
	}
	entry := banEntry{
		cidr:         cidr,
		scope:        scope,
		rule:         p.name,
		source:       "auto",
		expiresAtNs:  expiresAtNs,
		offenseCount: offCount,
		localPending: localPending,
		localBatch:   localBatch,
		net:          banNet,
		exact:        isExact,
		exactKey:     ek,
	}
	h.putBanLocked(entry)
	h.rebuildCIDRSliceLocked()

	if queueRemote && h.remote {
		select {
		case h.flushNotify <- struct{}{}:
		default:
		}
	}
	return score, expiresAtNs, offCount, true
}

func (h *guardHub) putBanLocked(entry banEntry) {
	h.bans[banKey(entry.cidr, entry.scope)] = entry
	if entry.exact {
		shard := &h.shards[entry.exactKey.shard(stateShardCount-1)]
		shard.mu.Lock()
		shard.exact[exactBanKey{ip: entry.exactKey, scope: entry.scope}] = entry
		shard.mu.Unlock()
	}
}

func (h *guardHub) deleteBanLocked(cidr, scope string) {
	mk := banKey(cidr, scope)
	entry, exists := h.bans[mk]
	if !exists {
		return
	}
	delete(h.bans, mk)
	if entry.exact {
		shard := &h.shards[entry.exactKey.shard(stateShardCount-1)]
		shard.mu.Lock()
		delete(shard.exact, exactBanKey{ip: entry.exactKey, scope: scope})
		shard.mu.Unlock()
	}
}

func (h *guardHub) rebuildCIDRSliceLocked() {
	var list []cidrBan
	for _, entry := range h.bans {
		if !entry.exact && entry.net != nil {
			list = append(list, cidrBan{net: entry.net, ban: entry})
		}
	}
	h.cidrBans.Store(list)
}

func (h *guardHub) sweepLoop() {
	defer h.wg.Done()
	interval := h.cleanupInterval
	if interval <= 0 {
		interval = time.Minute
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			h.sweep(h.now().UnixNano())
		case <-h.ctx.Done():
			return
		}
	}
}

func (h *guardHub) sweep(nowNs int64) {
	h.mu.Lock()
	defer h.mu.Unlock()

	removedCIDR := false
	for mk, entry := range h.bans {
		if entry.expiresAtNs != 0 && nowNs >= entry.expiresAtNs {
			delete(h.bans, mk)
			if entry.exact {
				shard := &h.shards[entry.exactKey.shard(stateShardCount-1)]
				shard.mu.Lock()
				delete(shard.exact, exactBanKey{ip: entry.exactKey, scope: entry.scope})
				shard.mu.Unlock()
			} else {
				removedCIDR = true
			}
		}
	}
	if removedCIDR {
		h.rebuildCIDRSliceLocked()
	}

	for sk, st := range h.strikes {
		if nowNs >= st.windowEnd {
			delete(h.strikes, sk)
		}
	}
	for okKey, off := range h.offenses {
		if nowNs >= off.expiresAt {
			delete(h.offenses, okKey)
		}
	}
	if underMemoryPressure() {
		for sk, st := range h.strikes {
			if st.count == 1 {
				delete(h.strikes, sk)
			}
		}
	}
	atomic.StoreInt64(&h.trackedHits, int64(len(h.strikes)))
}

func (h *guardHub) syncLoop() {
	defer h.wg.Done()
	for {
		if h.ctx.Err() != nil {
			return
		}
		h.mu.Lock()
		epoch := h.epoch
		seq := h.seq
		h.mu.Unlock()

		url := fmt.Sprintf("%s/v1/sync?epoch=%s&since_seq=%d&wait_ms=15000", h.baseURL, epoch, seq)
		req, err := http.NewRequestWithContext(h.ctx, http.MethodGet, url, nil)
		if err != nil {
			h.sleepOrDone(h.syncInterval)
			continue
		}
		if h.token != "" {
			req.Header.Set("Authorization", "Bearer "+h.token)
		}
		res, err := h.client.Do(req)
		if err != nil {
			if h.ctx.Err() != nil {
				return
			}
			h.logEvent("daemon_sync_error", "*", "daemon", "", "", h.endpoint, 0, 0, 0)
			h.sleepOrDone(h.syncInterval)
			continue
		}
		if res.StatusCode != http.StatusOK {
			_, _ = io.Copy(io.Discard, res.Body)
			_ = res.Body.Close()
			h.logEvent("daemon_sync_status", "*", "daemon", "", "", h.endpoint, res.StatusCode, 0, 0)
			h.sleepOrDone(h.syncInterval)
			continue
		}
		var payload wireSyncResponse
		decErr := json.NewDecoder(res.Body).Decode(&payload)
		_, _ = io.Copy(io.Discard, res.Body)
		_ = res.Body.Close()
		if decErr != nil {
			h.logEvent("daemon_sync_decode", "*", "daemon", "", "", h.endpoint, 0, 0, 0)
			h.sleepOrDone(h.syncInterval)
			continue
		}
		h.applySyncResponse(payload)
	}
}

func (h *guardHub) applySyncResponse(resp wireSyncResponse) {
	h.mu.Lock()
	defer h.mu.Unlock()

	if resp.Mode == "snapshot" {
		allow := parseAllowlistStrings(resp.Allowlist)
		preserved := make(map[string]banEntry)
		for mk, entry := range h.bans {
			if entry.localPending && !isBanAllowlisted(allow, entry) {
				preserved[mk] = entry
			}
		}
		for i := 0; i < stateShardCount; i++ {
			shard := &h.shards[i]
			shard.mu.Lock()
			shard.exact = make(map[exactBanKey]banEntry)
			shard.mu.Unlock()
		}
		h.bans = make(map[string]banEntry, len(resp.Bans)+len(preserved))
		for i := 0; i < len(resp.Bans); i++ {
			if entry, ok := wireToBan(resp.Bans[i]); ok {
				h.putBanLocked(entry)
			}
		}
		for mk, entry := range preserved {
			if _, exists := h.bans[mk]; !exists {
				h.putBanLocked(entry)
			}
		}
		h.rebuildCIDRSliceLocked()
		h.allowlist.Store(allow)
		h.epoch = resp.Epoch
		h.seq = resp.Seq
		return
	}

	changedCIDR := false
	if resp.AllowlistUpdated {
		allow := parseAllowlistStrings(resp.Allowlist)
		h.allowlist.Store(allow)
		var toDrop []banEntry
		for _, entry := range h.bans {
			if entry.localPending && isBanAllowlisted(allow, entry) {
				toDrop = append(toDrop, entry)
			}
		}
		for i := 0; i < len(toDrop); i++ {
			if !toDrop[i].exact {
				changedCIDR = true
			}
			h.deleteBanLocked(toDrop[i].cidr, toDrop[i].scope)
		}
	}
	for i := 0; i < len(resp.Upserts); i++ {
		if entry, ok := wireToBan(resp.Upserts[i]); ok {
			if !entry.exact {
				changedCIDR = true
			}
			h.putBanLocked(entry)
		}
	}
	for i := 0; i < len(resp.Removes); i++ {
		rem := resp.Removes[i]
		if existing, ok := h.bans[banKey(rem.CIDR, rem.Scope)]; ok && !existing.exact {
			changedCIDR = true
		}
		h.deleteBanLocked(rem.CIDR, rem.Scope)
	}
	if changedCIDR {
		h.rebuildCIDRSliceLocked()
	}
	if resp.Epoch != "" {
		h.epoch = resp.Epoch
	}
	if resp.Seq > h.seq {
		h.seq = resp.Seq
	}
}

func (h *guardHub) flushLoop() {
	defer h.wg.Done()
	interval := h.syncInterval
	if interval <= 0 {
		interval = 250 * time.Millisecond
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-h.ctx.Done():
			return
		case <-ticker.C:
			h.flushPending()
		case <-h.flushNotify:
			h.flushPending()
		}
	}
}

func (h *guardHub) flushPending() {
	h.mu.Lock()
	if len(h.pending) == 0 {
		h.mu.Unlock()
		return
	}
	batch := h.pending
	h.pending = make(map[strikeKey]*pendingEvent)
	h.batchSeq++
	batchIDNum := h.batchSeq
	batchID := fmt.Sprintf("%s-%d", h.batchPrefix, batchIDNum)
	for sk := range batch {
		mk := banKey(sk.cidr, sk.scope)
		if entry, exists := h.bans[mk]; exists && entry.localPending && entry.localBatch == 0 {
			entry.localBatch = batchIDNum
			h.bans[mk] = entry
		}
	}
	h.mu.Unlock()

	events := make([]pendingEvent, 0, len(batch))
	for _, ev := range batch {
		events = append(events, *ev)
	}
	body, err := json.Marshal(map[string]interface{}{
		"batch_id": batchID,
		"events":   events,
	})
	if err != nil {
		h.requeueBatch(batch, batchIDNum)
		return
	}
	reqCtx, cancel := context.WithTimeout(h.ctx, 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(reqCtx, http.MethodPost, h.baseURL+"/v1/events", bytes.NewReader(body))
	if err != nil {
		h.requeueBatch(batch, batchIDNum)
		return
	}
	req.Header.Set("Content-Type", "application/json")
	if h.token != "" {
		req.Header.Set("Authorization", "Bearer "+h.token)
	}
	res, err := h.client.Do(req)
	if err != nil {
		h.requeueBatch(batch, batchIDNum)
		if h.ctx.Err() == nil {
			h.logEvent("daemon_flush_error", "*", "daemon", "", "", h.endpoint, 0, len(events), 0)
		}
		return
	}
	if res.StatusCode != http.StatusOK {
		_, _ = io.Copy(io.Discard, res.Body)
		_ = res.Body.Close()
		h.requeueBatch(batch, batchIDNum)
		h.logEvent("daemon_flush_status", "*", "daemon", "", "", h.endpoint, res.StatusCode, len(events), 0)
		return
	}
	var resp wireEventsResponse
	decErr := json.NewDecoder(res.Body).Decode(&resp)
	_, _ = io.Copy(io.Discard, res.Body)
	_ = res.Body.Close()
	if decErr != nil {
		h.requeueBatch(batch, batchIDNum)
		h.logEvent("daemon_flush_decode", "*", "daemon", "", "", h.endpoint, 0, len(events), 0)
		return
	}

	skippedCIDRs := make(map[string]struct{}, len(resp.Skipped))
	for i := 0; i < len(resp.Skipped); i++ {
		if resp.Skipped[i].Reason == "allowlisted" && resp.Skipped[i].CIDR != "" {
			skippedCIDRs[resp.Skipped[i].CIDR] = struct{}{}
		}
	}

	h.mu.Lock()
	changedCIDR := false
	var toDelete []banEntry
	for mk, entry := range h.bans {
		if !entry.localPending {
			continue
		}
		if _, isSkipped := skippedCIDRs[entry.cidr]; isSkipped {
			toDelete = append(toDelete, entry)
			continue
		}
		if entry.localBatch == batchIDNum {
			entry.localPending = false
			entry.localBatch = 0
			h.bans[mk] = entry
		}
	}
	for i := 0; i < len(toDelete); i++ {
		if !toDelete[i].exact {
			changedCIDR = true
		}
		h.deleteBanLocked(toDelete[i].cidr, toDelete[i].scope)
	}
	for i := 0; i < len(resp.Upserts); i++ {
		if entry, ok := wireToBan(resp.Upserts[i]); ok {
			if !entry.exact {
				changedCIDR = true
			}
			h.putBanLocked(entry)
		}
	}
	if changedCIDR {
		h.rebuildCIDRSliceLocked()
	}
	h.mu.Unlock()
}

func (h *guardHub) requeueBatch(batch map[strikeKey]*pendingEvent, batchIDNum uint64) {
	h.mu.Lock()
	defer h.mu.Unlock()
	for sk, old := range batch {
		cur := h.pending[sk]
		if cur == nil {
			cp := *old
			h.pending[sk] = &cp
		} else {
			cur.Count += old.Count
			if old.FirstAtNs < cur.FirstAtNs {
				cur.FirstAtNs = old.FirstAtNs
			}
			if old.LastAtNs > cur.LastAtNs {
				cur.LastAtNs = old.LastAtNs
			}
		}
		mk := banKey(sk.cidr, sk.scope)
		if entry, exists := h.bans[mk]; exists && entry.localPending && entry.localBatch == batchIDNum {
			entry.localBatch = 0
			h.bans[mk] = entry
		}
	}
}

func (h *guardHub) logEvent(action, scope, profile, name, ip, rule string, status, score int, untilNs int64) {
	interval := h.logInterval
	if interval <= 0 {
		interval = 10 * time.Second
	}
	now := h.now()
	key := action + "\x00" + scope + "\x00" + rule + "\x00" + ip

	h.logMu.Lock()
	b, exists := h.logBuckets[key]
	if !exists {
		h.logBuckets[key] = &logBucket{
			action:  action,
			scope:   scope,
			profile: profile,
			name:    name,
			ip:      ip,
			rule:    rule,
			lastAt:  now,
		}
		h.logMu.Unlock()
		emitJSONLog(name, action, scope, profile, ip, rule, status, score, untilNs, 0)
		return
	}
	if now.Sub(b.lastAt) < interval {
		b.suppressed++
		h.logMu.Unlock()
		return
	}
	suppressed := b.suppressed
	b.suppressed = 0
	b.lastAt = now
	h.logMu.Unlock()
	emitJSONLog(name, action, scope, profile, ip, rule, status, score, untilNs, suppressed)
}

func (h *guardHub) logFlushLoop() {
	defer h.wg.Done()
	interval := h.logInterval
	if interval <= 0 {
		interval = 10 * time.Second
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-h.ctx.Done():
			return
		case <-ticker.C:
			h.flushLogBuckets(h.now())
		}
	}
}

func (h *guardHub) flushLogBuckets(now time.Time) {
	interval := h.logInterval
	if interval <= 0 {
		interval = 10 * time.Second
	}
	h.logMu.Lock()
	var toEmit []logBucket
	for key, b := range h.logBuckets {
		if now.Sub(b.lastAt) >= interval {
			if b.suppressed > 0 {
				toEmit = append(toEmit, *b)
			}
			delete(h.logBuckets, key)
		}
	}
	h.logMu.Unlock()
	for i := 0; i < len(toEmit); i++ {
		b := toEmit[i]
		emitJSONLog(b.name, b.action, b.scope, b.profile, b.ip, b.rule, 0, 0, 0, b.suppressed)
	}
}

func (h *guardHub) sleepOrDone(d time.Duration) {
	if d <= 0 {
		d = 250 * time.Millisecond
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-timer.C:
	case <-h.ctx.Done():
	}
}

func wireToBan(wb wireBan) (banEntry, bool) {
	n, err := parseSingleCIDR(wb.CIDR)
	if err != nil {
		return banEntry{}, false
	}
	ek, isExact := exactHostKey(n)
	return banEntry{
		cidr:         n.String(),
		scope:        wb.Scope,
		rule:         wb.Rule,
		source:       wb.Source,
		expiresAtNs:  wb.ExpiresAtNs,
		offenseCount: wb.OffenseCount,
		seq:          wb.Seq,
		net:          n,
		exact:        isExact,
		exactKey:     ek,
	}, true
}

func banKey(cidr, scope string) string {
	return scope + "\x00" + cidr
}

func isActiveEntry(e banEntry, nowNs int64) bool {
	return e.expiresAtNs == 0 || nowNs < e.expiresAtNs
}

func isStrongerEntry(a, b banEntry) bool {
	if a.expiresAtNs == 0 && b.expiresAtNs != 0 {
		return true
	}
	if b.expiresAtNs == 0 && a.expiresAtNs != 0 {
		return false
	}
	return a.expiresAtNs > b.expiresAtNs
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

func durationMs(d time.Duration) int64 {
	return int64(d / time.Millisecond)
}

func randomHexPrefix() string {
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		return strconv.FormatInt(time.Now().UnixNano(), 16)
	}
	return hex.EncodeToString(b[:])
}

func underMemoryPressure() bool {
	if isHigh("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max", false) {
		return true
	}
	return isHigh("/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes", true)
}

func isHigh(curPath, maxPath string, v1 bool) bool {
	maxRaw, err := os.ReadFile(maxPath)
	if err != nil {
		return false
	}
	maxStr := strings.TrimSpace(string(maxRaw))
	if maxStr == "" || maxStr == "max" {
		return false
	}
	limit, err := strconv.ParseUint(maxStr, 10, 64)
	if err != nil || limit == 0 || (v1 && limit >= (1<<60)) {
		return false
	}
	curRaw, err := os.ReadFile(curPath)
	if err != nil {
		return false
	}
	used, err := strconv.ParseUint(strings.TrimSpace(string(curRaw)), 10, 64)
	if err != nil {
		return false
	}
	return float64(used) >= float64(limit)*0.85
}

func parseAllowlistStrings(raw []string) []*net.IPNet {
	allow := make([]*net.IPNet, 0, len(raw))
	for i := 0; i < len(raw); i++ {
		if n, err := parseSingleCIDR(raw[i]); err == nil {
			allow = append(allow, n)
		}
	}
	return allow
}

func isBanAllowlisted(allow []*net.IPNet, entry banEntry) bool {
	if len(allow) == 0 || entry.net == nil {
		return false
	}
	for i := 0; i < len(allow); i++ {
		if allow[i].Contains(entry.net.IP) || entry.net.Contains(allow[i].IP) {
			return true
		}
	}
	return false
}

type guardLogPayload struct {
	Level       string `json:"level"`
	Plugin      string `json:"plugin"`
	Name        string `json:"name"`
	Action      string `json:"action"`
	Scope       string `json:"scope"`
	Profile     string `json:"profile"`
	ClientIP    string `json:"client_ip"`
	Rule        string `json:"rule"`
	Status      int    `json:"status"`
	Score       int    `json:"score"`
	BannedUntil string `json:"banned_until"`
	Suppressed  int    `json:"suppressed"`
}

func emitJSONLog(name, action, scope, profile, ip, rule string, status, score int, untilNs int64, suppressed int) {
	untilValue := ""
	if untilNs > 0 {
		untilValue = time.Unix(0, untilNs).UTC().Format(time.RFC3339)
	}
	raw, err := json.Marshal(guardLogPayload{
		Level:       "info",
		Plugin:      "supabaseguard",
		Name:        name,
		Action:      action,
		Scope:       scope,
		Profile:     profile,
		ClientIP:    ip,
		Rule:        rule,
		Status:      status,
		Score:       score,
		BannedUntil: untilValue,
		Suppressed:  suppressed,
	})
	if err != nil {
		return
	}
	_, _ = os.Stdout.Write(append(raw, '\n'))
}
