// Permissions are enforced by the runtime for fetch, sockets and module loading.
export function externalNetworkHosts(value: unknown = []): string[] {
  if (!Array.isArray(value) || value.length > 32) throw new Error('Invalid function network policy')
  const hosts = value.map((entry) => {
    if (typeof entry !== 'string' || entry !== entry.trim().toLowerCase() || /[\s*%\\/@?#]/.test(entry)) {
      throw new Error('Invalid function network destination')
    }
    const parsed = new URL(`tcp://${entry}`)
    const host = parsed.hostname
    const port = Number(parsed.port)
    if (!host || !parsed.port || port < 1 || port > 65535 || String(port) !== parsed.port ||
        parsed.host !== entry || parsed.pathname || host === 'localhost' ||
        /\.(localhost|local|internal|test|invalid)$/.test(host)) {
      throw new Error('Invalid function network destination')
    }
    if (host.startsWith('[')) {
      if (!/^\[[23][0-9a-f]{3}:/.test(host) || /^\[2001:db8:/.test(host)) {
        throw new Error('Nonpublic function network destination')
      }
    } else if (/^[0-9.]+$/.test(host)) {
      const [a, b, c] = host.split('.').map(Number)
      if (host.split('.').length !== 4 || host.split('.').some(part => Number(part) > 255) ||
          a === 0 || a === 10 || a === 127 || a >= 224 ||
          (a === 100 && b >= 64 && b <= 127) || (a === 169 && b === 254) ||
          (a === 172 && b >= 16 && b <= 31) || (a === 192 && (b === 168 || b === 0)) ||
          (a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100))) ||
          (a === 203 && b === 0 && c === 113)) throw new Error('Nonpublic function network destination')
    } else if (!/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(host)) {
      throw new Error('Invalid external function API domain')
    }
    return entry
  })
  if (new Set(hosts).size !== hosts.length || [...hosts].sort().join(',') !== hosts.join(',')) {
    throw new Error('Noncanonical function network policy')
  }
  return hosts
}

const MANAGED_HOSTS_BEGIN = '# BEGIN SUPABASE_FUNCTIONS_DNS'
const MANAGED_HOSTS_END = '# END SUPABASE_FUNCTIONS_DNS'
const MANAGED_META_PATTERN = /^#\s*expires=(\d+)\s+host=([a-z0-9.-]+)\s*$/
const DEFAULT_HOSTS_PATH = '/etc/hosts'
const DEFAULT_TENANT_CONFIG_DIR = '/home/deno/tenant-config'
const DEFAULT_DNS_PIN_TTL_MS = 300_000
const fqdnPattern = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/
const textEncoder = new TextEncoder()
let pinning: Promise<void> = Promise.resolve()

export type PinHostsOptions = {
  hostsPath?: string
  tenantConfigDir?: string
  ttlMs?: number
  nowMs?: () => number
  resolveDns?: (host: string, recordType: 'A' | 'AAAA') => Promise<string[]>
}

type ManagedHostEntry = {
  host: string
  addresses: string[]
  expiresAt: number
}

type ParsedHostsFile = {
  baseLines: string[]
  legacyByHost: Map<string, string[]>
  managed: Map<string, ManagedHostEntry>
  hasMalformedManaged: boolean
  hadDuplicateBaseLines: boolean
}

function isIpLiteral(host: string): boolean {
  return /^[0-9.]+$/.test(host) || host.startsWith('[') || host.includes(':')
}

function isExternalDomainName(host: string): boolean {
  return fqdnPattern.test(host) &&
    !host.endsWith('.localhost') &&
    !host.endsWith('.local') &&
    !host.endsWith('.internal') &&
    !host.endsWith('.test') &&
    !host.endsWith('.invalid')
}

function publicAddress(address: string) {
  if (!/^[0-9.]+$/.test(address) && !address.includes(':')) throw new Error('Invalid DNS address')
  externalNetworkHosts([`${address.includes(':') ? `[${address}]` : address}:443`])
  if (/^200[12]:/i.test(address) &&
      (/^2002:/i.test(address) || parseInt(address.split(':')[1] || '0', 16) < 0x200)) {
    throw new Error('Nonpublic DNS address')
  }
}

function isPublicAddressSafe(address: string): boolean {
  try {
    publicAddress(address)
    return true
  } catch {
    return false
  }
}

function parseHostsFile(text: string): ParsedHostsFile {
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const baseLines: string[] = []
  const seenBaseEntries = new Set<string>()
  const legacyByHost = new Map<string, string[]>()
  const managed = new Map<string, ManagedHostEntry>()
  let inManaged = false
  let sawBegin = false
  let sawEnd = false
  let hasMalformedManaged = false
  let hadDuplicateBaseLines = false
  let currentMeta: { host: string; expiresAt: number } | null = null

  const pushLegacy = (host: string, address: string) => {
    const existing = legacyByHost.get(host) ?? []
    if (!existing.includes(address)) existing.push(address)
    legacyByHost.set(host, existing)
  }

  const upsertManaged = (host: string, address: string, expiresAt: number) => {
    const existing = managed.get(host)
    if (!existing) {
      managed.set(host, { host, addresses: [address], expiresAt })
      return
    }
    if (!existing.addresses.includes(address)) existing.addresses.push(address)
    if (expiresAt < existing.expiresAt) {
      existing.expiresAt = expiresAt
      hasMalformedManaged = true
    }
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim()
    if (trimmed === MANAGED_HOSTS_BEGIN) {
      if (inManaged || sawBegin) hasMalformedManaged = true
      inManaged = true
      sawBegin = true
      currentMeta = null
      continue
    }
    if (trimmed === MANAGED_HOSTS_END) {
      if (!inManaged || sawEnd) hasMalformedManaged = true
      inManaged = false
      sawEnd = true
      currentMeta = null
      continue
    }
    if (inManaged) {
      if (!trimmed) continue
      if (trimmed.startsWith('#')) {
        const meta = trimmed.match(MANAGED_META_PATTERN)
        if (meta) {
          const parsedExpiry = Number(meta[1])
          currentMeta = {
            host: meta[2].toLowerCase(),
            expiresAt: Number.isSafeInteger(parsedExpiry) && parsedExpiry >= 0 ? parsedExpiry : 0,
          }
        } else {
          hasMalformedManaged = true
        }
        continue
      }
      const parts = trimmed.split('#')[0].trim().split(/\s+/)
      if (parts.length < 2) {
        hasMalformedManaged = true
        continue
      }
      const address = parts[0].toLowerCase()
      for (const rawHost of parts.slice(1)) {
        const host = rawHost.toLowerCase()
        const expiresAt = currentMeta && currentMeta.host === host ? currentMeta.expiresAt : 0
        upsertManaged(host, address, expiresAt)
      }
      continue
    }
    if (!trimmed) {
      if (baseLines.length > 0 && baseLines[baseLines.length - 1] !== '') {
        baseLines.push('')
      }
      continue
    }
    if (!trimmed.startsWith('#')) {
      const parts = trimmed.split('#')[0].trim().split(/\s+/)
      if (parts.length >= 2) {
        const address = parts[0].toLowerCase()
        const normalizedKey = `${address} ${parts.slice(1).map((h) => h.toLowerCase()).join(' ')}`
        if (seenBaseEntries.has(normalizedKey)) {
          hadDuplicateBaseLines = true
          continue
        }
        seenBaseEntries.add(normalizedKey)
        for (const rawHost of parts.slice(1)) {
          pushLegacy(rawHost.toLowerCase(), address)
        }
      }
    }
    baseLines.push(rawLine)
  }

  if (inManaged) hasMalformedManaged = true
  while (baseLines.length > 0 && baseLines[baseLines.length - 1] === '') {
    baseLines.pop()
  }
  return { baseLines, legacyByHost, managed, hasMalformedManaged, hadDuplicateBaseLines }
}

function stripHostsFromBaseLines(baseLines: string[], stripHosts: Set<string>): string[] {
  if (stripHosts.size === 0) return baseLines
  const result: string[] = []
  for (const line of baseLines) {
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith('#')) {
      if (trimmed || (result.length > 0 && result[result.length - 1] !== '')) {
        result.push(line)
      }
      continue
    }
    const hashIndex = line.indexOf('#')
    const body = hashIndex >= 0 ? line.slice(0, hashIndex) : line
    const comment = hashIndex >= 0 ? line.slice(hashIndex) : ''
    const parts = body.trim().split(/\s+/)
    if (parts.length < 2) {
      result.push(line)
      continue
    }
    const address = parts[0]
    const kept = parts.slice(1).filter((name) => !stripHosts.has(name.toLowerCase()))
    if (kept.length === 0) continue
    if (kept.length === parts.length - 1) {
      result.push(line)
    } else {
      result.push(`${address} ${kept.join(' ')}${comment ? ' ' + comment.trim() : ''}`)
    }
  }
  while (result.length > 0 && result[result.length - 1] === '') {
    result.pop()
  }
  return result
}

function pruneUnlistedLegacyPublicLines(baseLines: string[], activeHosts: Set<string>): string[] {
  const result: string[] = []
  for (const line of baseLines) {
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith('#')) {
      if (trimmed || (result.length > 0 && result[result.length - 1] !== '')) {
        result.push(line)
      }
      continue
    }
    const hashIndex = line.indexOf('#')
    const body = hashIndex >= 0 ? line.slice(0, hashIndex) : line
    const comment = hashIndex >= 0 ? line.slice(hashIndex) : ''
    const parts = body.trim().split(/\s+/)
    if (parts.length < 2 || !isPublicAddressSafe(parts[0].toLowerCase())) {
      result.push(line)
      continue
    }
    const kept = parts.slice(1).filter((name) => {
      const lower = name.toLowerCase()
      return !isExternalDomainName(lower) || activeHosts.has(lower)
    })
    if (kept.length === 0) continue
    if (kept.length === parts.length - 1) {
      result.push(line)
    } else {
      result.push(`${parts[0]} ${kept.join(' ')}${comment ? ' ' + comment.trim() : ''}`)
    }
  }
  while (result.length > 0 && result[result.length - 1] === '') {
    result.pop()
  }
  return result
}

function renderHostsFile(baseLines: string[], managed: Map<string, ManagedHostEntry>): string {
  const out = [...baseLines]
  const entries = [...managed.values()]
    .filter((entry) => entry.addresses.length > 0)
    .sort((a, b) => a.host.localeCompare(b.host))
  if (entries.length > 0) {
    out.push(MANAGED_HOSTS_BEGIN)
    for (const entry of entries) {
      const uniqueAddrs = [...new Set(entry.addresses.map((addr) => addr.toLowerCase()))].sort()
      out.push(`# expires=${entry.expiresAt} host=${entry.host}`)
      for (const addr of uniqueAddrs) {
        out.push(`${addr} ${entry.host}`)
      }
    }
    out.push(MANAGED_HOSTS_END)
  }
  return out.length > 0 ? out.join('\n') + '\n' : ''
}

function writeHostsInPlace(path: string, content: string): void {
  const bytes = textEncoder.encode(content)
  // Rewrite in place to preserve the inode across single-file bind mounts (avoiding EBUSY on rename).
  // Opening with { read: true, write: true } without append starts at offset 0 (edge-runtime omits Deno.SeekMode).
  const file = Deno.openSync(path, { read: true, write: true })
  try {
    let offset = 0
    while (offset < bytes.byteLength) {
      const written = file.writeSync(bytes.subarray(offset))
      if (written <= 0) throw new Error('Short write persisting function DNS map')
      offset += written
    }
    file.truncateSync(bytes.byteLength)
    file.syncSync()
  } finally {
    file.close()
  }
}

async function readActiveAllowlistHosts(tenantConfigDir: string): Promise<{ hosts: Set<string>; complete: boolean }> {
  const hosts = new Set<string>()
  let complete = true
  try {
    for await (const entry of Deno.readDir(tenantConfigDir)) {
      if (!entry.isFile || !entry.name.endsWith('.json')) continue
      const fullPath = `${tenantConfigDir}/${entry.name}`
      try {
        const info = await Deno.lstat(fullPath)
        if (!info.isFile || info.isSymlink) {
          complete = false
          continue
        }
        const parsed = JSON.parse(await Deno.readTextFile(fullPath))
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          complete = false
          continue
        }
        const allowlist = (parsed as { network_allowlist?: unknown }).network_allowlist ?? []
        const validated = externalNetworkHosts(allowlist)
        for (const dest of validated) {
          const host = new URL(`tcp://${dest}`).hostname.toLowerCase()
          if (!isIpLiteral(host)) hosts.add(host)
        }
      } catch {
        // Isolate unreadable or malformed tenant projections without wiping other tenants' pins.
        complete = false
      }
    }
  } catch {
    return { hosts, complete: false }
  }
  return { hosts, complete }
}

export async function pinNetworkHosts(approved: string[], options: PinHostsOptions = {}) {
  if (approved.length === 0) return
  const hostsPath = options.hostsPath ?? DEFAULT_HOSTS_PATH
  const tenantConfigDir = options.tenantConfigDir ?? DEFAULT_TENANT_CONFIG_DIR
  const ttlSec = Math.max(1, Math.ceil((options.ttlMs ?? DEFAULT_DNS_PIN_TTL_MS) / 1000))
  const nowMs = options.nowMs ?? Date.now
  const resolveDns = options.resolveDns ?? ((host: string, recordType: 'A' | 'AAAA') => Deno.resolveDns(host, recordType))

  const operation = pinning.then(async () => {
    const requestedHosts = [...new Set(
      approved
        .map((entry) => new URL(`tcp://${entry}`).hostname.toLowerCase())
        .filter((host) => !isIpLiteral(host)),
    )]
    if (requestedHosts.length === 0) return

    const nowSec = Math.floor(nowMs() / 1000)
    const initialParsed = parseHostsFile(await Deno.readTextFile(hostsPath))
    const resolvedUpdates = new Map<string, ManagedHostEntry>()

    for (const host of requestedHosts) {
      const legacyAddresses = initialParsed.legacyByHost.get(host) ?? []
      for (const address of legacyAddresses) publicAddress(address)
      const managedEntry = initialParsed.managed.get(host)
      if (managedEntry) {
        for (const address of managedEntry.addresses) publicAddress(address)
      }
      const isFresh = Boolean(
        managedEntry &&
        managedEntry.addresses.length > 0 &&
        managedEntry.expiresAt > nowSec &&
        legacyAddresses.length === 0,
      )
      if (isFresh) continue

      const answers = await Promise.allSettled([resolveDns(host, 'A'), resolveDns(host, 'AAAA')])
      const addresses = [...new Set(
        answers.flatMap((answer) => answer.status === 'fulfilled' ? answer.value.map((value) => value.toLowerCase()) : []),
      )].sort()
      if (addresses.length === 0) throw new Error('External function API DNS is unavailable')
      for (const address of addresses) publicAddress(address)
      resolvedUpdates.set(host, { host, addresses, expiresAt: nowSec + ttlSec })
    }

    if (resolvedUpdates.size === 0 && !initialParsed.hasMalformedManaged && !initialParsed.hadDuplicateBaseLines) {
      return
    }

    const activeScan = await readActiveAllowlistHosts(tenantConfigDir)
    const activeHosts = new Set(activeScan.hosts)
    for (const host of requestedHosts) activeHosts.add(host)

    // Re-read synchronously right before rewriting so concurrent host-side pruning is preserved.
    const latestText = Deno.readTextFileSync(hostsPath)
    const latestParsed = parseHostsFile(latestText)
    const stripHosts = new Set<string>(resolvedUpdates.keys())
    for (const host of requestedHosts) {
      if (latestParsed.legacyByHost.has(host)) stripHosts.add(host)
    }

    let nextBaseLines = stripHostsFromBaseLines(latestParsed.baseLines, stripHosts)
    if (activeScan.complete) {
      nextBaseLines = pruneUnlistedLegacyPublicLines(nextBaseLines, activeHosts)
    }

    const nextManaged = new Map<string, ManagedHostEntry>()
    for (const [host, entry] of latestParsed.managed) {
      if (resolvedUpdates.has(host)) continue
      const keepActive = activeScan.complete ? activeHosts.has(host) : (activeHosts.has(host) || entry.expiresAt > nowSec)
      if (keepActive && entry.addresses.length > 0) {
        nextManaged.set(host, entry)
      }
    }
    for (const [host, entry] of resolvedUpdates) {
      nextManaged.set(host, entry)
    }

    const nextText = renderHostsFile(nextBaseLines, nextManaged)
    if (nextText !== latestText) {
      // Pin before module loading or worker creation. Workers cannot access this
      // file through their virtual filesystem or obtain write permission to it.
      writeHostsInPlace(hostsPath, nextText)
    }

    const persistedParsed = parseHostsFile(Deno.readTextFileSync(hostsPath))
    for (const [host, expected] of resolvedUpdates) {
      const persisted = persistedParsed.managed.get(host)
      if (!persisted || expected.addresses.some((address) => !persisted.addresses.includes(address))) {
        throw new Error('Function API DNS pins could not be persisted')
      }
    }
  })
  pinning = operation.then(() => {}, () => {})
  await operation
}

const projectUuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const servicePathPattern = /^\/home\/deno\/runtime\/code\/([^/]+)\/[0-9a-f]{64}\/[A-Za-z][A-Za-z0-9_-]{0,63}$/

export async function workerPermissions(
  project: string,
  external: unknown = [],
  databaseUrl?: string,
  servicePath = '',
  projectUuid?: string,
) {
  if (!/^[a-z_][a-z0-9_]{2,39}$/.test(project)) throw new Error('Invalid function project')
  if (projectUuid !== undefined && !projectUuidPattern.test(projectUuid)) {
    throw new Error('Invalid function project identity')
  }
  if (servicePath) {
    const match = servicePath.match(servicePathPattern)
    const tenantSegment = match?.[1]
    const isOwnSlug = tenantSegment === project
    const isOwnUuid = Boolean(
      tenantSegment && projectUuidPattern.test(tenantSegment) && (!projectUuid || tenantSegment === projectUuid),
    )
    if (!isOwnSlug && !isOwnUuid) {
      throw new Error('Invalid function service path')
    }
  }
  const approved = externalNetworkHosts(external)
  await pinNetworkHosts(approved)
  const gateway = `supabase-nginx-${project}:8080`
  const allowNet = [gateway, ...approved]
  if (databaseUrl) {
    const database = new URL(databaseUrl)
    if (!['postgres:', 'postgresql:'].includes(database.protocol) || !database.hostname ||
        database.pathname !== `/_supabase_${project}`) throw new Error('Invalid function database identity')
    allowNet.push(`${database.hostname}:${database.port || '5432'}`)
  }
  return {
    allow_net: [...new Set(allowNet)],
    allow_import: [gateway, ...approved],
    allow_env: [],
    allow_read: servicePath ? ['/tmp', servicePath] : ['/tmp'],
    allow_write: ['/tmp'],
    deny_run: [],
    deny_ffi: [],
    allow_sys: ['hostname'],
  }
}
