// Reads Linux cgroup v2 memory limits, reclaimable cache, PSI stalls, and events directly from /sys/fs/cgroup.
// Degrades without imposing synthetic limits when cgroup v2 files are absent or unbounded ("max").

export type CgroupMemorySnapshot = {
  available: boolean
  currentBytes: number | null
  reclaimableCacheBytes: number
  effectiveUsedBytes: number | null
  highBytes: number | null
  maxBytes: number | null
  ceilingBytes: number | null
  someAvg10: number | null
  fullAvg10: number | null
  highEvents: number | null
  maxEvents: number | null
}

export type CgroupAdmissionReason =
  | 'ok'
  | 'memory_pressure'
  | 'insufficient_headroom'
  | 'cgroup_concurrency_limit'

export type CgroupAdmissionDecision = {
  admit: boolean
  reason: CgroupAdmissionReason
  derivedMaxGlobal: number
  headroomBytes: number | null
  snapshot: CgroupMemorySnapshot
}

const DEFAULT_CGROUP_ROOT = '/sys/fs/cgroup'

function parseByteValue(raw: string | null): number | null {
  if (raw === null) return null
  const trimmed = raw.trim()
  if (!trimmed || trimmed === 'max' || !/^\d+$/.test(trimmed)) return null
  const parsed = Number(trimmed)
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : null
}

function parseMemoryStat(raw: string | null): { inactiveFile: number; shmem: number } {
  let inactiveFile = 0
  let shmem = 0
  if (!raw) return { inactiveFile, shmem }
  for (const line of raw.split('\n')) {
    const space = line.indexOf(' ')
    if (space <= 0) continue
    const key = line.slice(0, space)
    if (key !== 'inactive_file' && key !== 'shmem') continue
    const value = Number(line.slice(space + 1).trim())
    if (!Number.isSafeInteger(value) || value < 0) continue
    if (key === 'inactive_file') inactiveFile = value
    else shmem = value
  }
  return { inactiveFile, shmem }
}

function parsePsiAvg10(raw: string | null): { someAvg10: number | null; fullAvg10: number | null } {
  let someAvg10: number | null = null
  let fullAvg10: number | null = null
  if (!raw) return { someAvg10, fullAvg10 }
  for (const line of raw.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed.startsWith('some ') && !trimmed.startsWith('full ')) continue
    const match = trimmed.match(/\bavg10=([0-9]+(?:\.[0-9]+)?)/)
    if (!match) continue
    const value = Number(match[1])
    if (!Number.isFinite(value) || value < 0) continue
    if (trimmed.startsWith('some ')) someAvg10 = value
    else fullAvg10 = value
  }
  return { someAvg10, fullAvg10 }
}

function parseMemoryEvents(raw: string | null): { highEvents: number | null; maxEvents: number | null } {
  let highEvents: number | null = null
  let maxEvents: number | null = null
  if (!raw) return { highEvents, maxEvents }
  for (const line of raw.split('\n')) {
    const space = line.indexOf(' ')
    if (space <= 0) continue
    const key = line.slice(0, space)
    if (key !== 'high' && key !== 'max') continue
    const value = Number(line.slice(space + 1).trim())
    if (!Number.isSafeInteger(value) || value < 0) continue
    if (key === 'high') highEvents = value
    else maxEvents = value
  }
  return { highEvents, maxEvents }
}

async function readTextOrNull(path: string): Promise<string | null> {
  try {
    return await Deno.readTextFile(path)
  } catch {
    return null
  }
}

export class CgroupAdmissionController {
  private readonly cgroupRoot: string
  private readonly platformMaxGlobal: number
  private readonly cacheUnavailable: boolean
  private unavailable = false
  private lastBaselineBytes: number | null = null
  private lastHighEvents: number | null = null
  private lastMaxEvents: number | null = null
  private throttleLatched = false

  constructor(platformMaxGlobal: number, cgroupRoot = DEFAULT_CGROUP_ROOT, cacheUnavailable = cgroupRoot === DEFAULT_CGROUP_ROOT) {
    this.platformMaxGlobal = platformMaxGlobal
    this.cgroupRoot = cgroupRoot
    this.cacheUnavailable = cacheUnavailable
  }

  async readSnapshot(): Promise<CgroupMemorySnapshot> {
    if (this.unavailable) {
      return {
        available: false,
        currentBytes: null,
        reclaimableCacheBytes: 0,
        effectiveUsedBytes: null,
        highBytes: null,
        maxBytes: null,
        ceilingBytes: null,
        someAvg10: null,
        fullAvg10: null,
        highEvents: null,
        maxEvents: null,
      }
    }
    const [currentRaw, highRaw, maxRaw, statRaw, pressureRaw, eventsRaw] = await Promise.all([
      readTextOrNull(`${this.cgroupRoot}/memory.current`),
      readTextOrNull(`${this.cgroupRoot}/memory.high`),
      readTextOrNull(`${this.cgroupRoot}/memory.max`),
      readTextOrNull(`${this.cgroupRoot}/memory.stat`),
      readTextOrNull(`${this.cgroupRoot}/memory.pressure`),
      readTextOrNull(`${this.cgroupRoot}/memory.events`),
    ])
    const available =
      currentRaw !== null ||
      highRaw !== null ||
      maxRaw !== null ||
      statRaw !== null ||
      pressureRaw !== null ||
      eventsRaw !== null
    if (!available) {
      if (this.cacheUnavailable) this.unavailable = true
      return {
        available: false,
        currentBytes: null,
        reclaimableCacheBytes: 0,
        effectiveUsedBytes: null,
        highBytes: null,
        maxBytes: null,
        ceilingBytes: null,
        someAvg10: null,
        fullAvg10: null,
        highEvents: null,
        maxEvents: null,
      }
    }
    const currentBytes = parseByteValue(currentRaw)
    const highBytes = parseByteValue(highRaw)
    const maxBytes = parseByteValue(maxRaw)
    const stat = parseMemoryStat(statRaw)
    // Subtract only clean inactive file cache; exclude shmem so tmpfs usage stays charged.
    const reclaimableCacheBytes = Math.max(0, stat.inactiveFile - stat.shmem)
    const effectiveUsedBytes = currentBytes !== null ? Math.max(0, currentBytes - reclaimableCacheBytes) : null
    const ceilingBytes =
      highBytes !== null && maxBytes !== null
        ? Math.min(highBytes, maxBytes)
        : (highBytes ?? maxBytes)
    const psi = parsePsiAvg10(pressureRaw)
    const events = parseMemoryEvents(eventsRaw)
    return {
      available: true,
      currentBytes,
      reclaimableCacheBytes,
      effectiveUsedBytes,
      highBytes,
      maxBytes,
      ceilingBytes,
      someAvg10: psi.someAvg10,
      fullAvg10: psi.fullAvg10,
      highEvents: events.highEvents,
      maxEvents: events.maxEvents,
    }
  }

  async evaluate(requestedMemoryMb: number, totalRunning: number): Promise<CgroupAdmissionDecision> {
    const snapshot = await this.readSnapshot()
    if (!snapshot.available) {
      return {
        admit: true,
        reason: 'ok',
        derivedMaxGlobal: this.platformMaxGlobal,
        headroomBytes: null,
        snapshot,
      }
    }
    if (totalRunning === 0 && snapshot.effectiveUsedBytes !== null) {
      this.lastBaselineBytes = snapshot.effectiveUsedBytes
    }
    let highIncreased = false
    if (snapshot.highEvents !== null) {
      if (this.lastHighEvents !== null && snapshot.highEvents > this.lastHighEvents) {
        highIncreased = true
      }
      this.lastHighEvents =
        this.lastHighEvents === null
          ? snapshot.highEvents
          : Math.max(this.lastHighEvents, snapshot.highEvents)
    }
    let maxIncreased = false
    if (snapshot.maxEvents !== null) {
      if (this.lastMaxEvents !== null && snapshot.maxEvents > this.lastMaxEvents) {
        maxIncreased = true
      }
      this.lastMaxEvents =
        this.lastMaxEvents === null
          ? snapshot.maxEvents
          : Math.max(this.lastMaxEvents, snapshot.maxEvents)
    }
    if (highIncreased || maxIncreased) {
      this.throttleLatched = true
    }
    const someStalling = snapshot.someAvg10 !== null && snapshot.someAvg10 > 0
    if (!someStalling && !highIncreased && !maxIncreased) {
      this.throttleLatched = false
    }

    const fullStall = snapshot.fullAvg10 !== null && snapshot.fullAvg10 > 0
    const activeThrottle = someStalling && this.throttleLatched
    const pressureElevated = fullStall || activeThrottle

    const requestedBytes = requestedMemoryMb * 1024 * 1024
    const headroomBytes =
      snapshot.ceilingBytes !== null && snapshot.effectiveUsedBytes !== null
        ? snapshot.ceilingBytes - snapshot.effectiveUsedBytes
        : null

    let derivedMaxGlobal = this.platformMaxGlobal
    if (snapshot.ceilingBytes !== null) {
      const budgetBytes =
        this.lastBaselineBytes !== null
          ? Math.max(0, snapshot.ceilingBytes - this.lastBaselineBytes)
          : snapshot.ceilingBytes
      const ceilingSlots = Math.floor(budgetBytes / requestedBytes)
      derivedMaxGlobal = Math.min(this.platformMaxGlobal, Math.max(0, ceilingSlots))
    }

    if (pressureElevated) {
      return { admit: false, reason: 'memory_pressure', derivedMaxGlobal, headroomBytes, snapshot }
    }
    if (headroomBytes !== null && headroomBytes < requestedBytes) {
      return { admit: false, reason: 'insufficient_headroom', derivedMaxGlobal, headroomBytes, snapshot }
    }
    if (snapshot.ceilingBytes !== null && derivedMaxGlobal === 0) {
      return { admit: false, reason: 'insufficient_headroom', derivedMaxGlobal, headroomBytes, snapshot }
    }
    if (totalRunning >= derivedMaxGlobal) {
      return { admit: false, reason: 'cgroup_concurrency_limit', derivedMaxGlobal, headroomBytes, snapshot }
    }
    return { admit: true, reason: 'ok', derivedMaxGlobal, headroomBytes, snapshot }
  }
}
