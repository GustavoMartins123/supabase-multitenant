// One trusted supervisor; fresh workers receive only their project's code and env.
// No remote imports are needed to start the runtime or validate project JWTs.
import { CgroupAdmissionController, type CgroupAdmissionDecision } from './cgroup-admission.ts'
import { externalNetworkHosts, workerPermissions } from './network-policy.ts'
const projectPattern = /^[a-z_][a-z0-9_]{2,39}$/
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const fields = ['project', 'uuid', 'jwt_secret', 'env', 'revision']
const envFields = ['SUPABASE_URL', 'SUPABASE_PUBLIC_URL', 'SUPABASE_ANON_KEY',
  'SUPABASE_SERVICE_ROLE_KEY', 'SUPABASE_DB_URL']
const running = new Map<string, number>()
let totalRunning = 0
const MAX_CONCURRENT_GLOBAL = 24
const MAX_ESZIP_CACHE_BYTES = 32 * 1024 * 1024
const MAX_ESZIP_CACHE_ENTRY_BYTES = 16 * 1024 * 1024
type CachedEszip = { bytes: Uint8Array; size: number }
const eszipBundles = new Map<string, CachedEszip>()
let eszipCacheBytes = 0
const parsedContextByPath = new Map<string, { sig: string; data: Tenant }>()
const parsedProjectionByPath = new Map<string, { sig: string; data: Projection }>()
const MAX_PARSED_CONTEXTS = 200
const secretNamePattern = /^[A-Za-z_][A-Za-z0-9_]{0,127}$/
const reservedSecretNames = new Set([
  'PATH', 'HOME', 'USER', 'SHELL', 'PWD', 'LANG', 'LC_ALL', 'TZ', 'HOST', 'PORT', 'HOSTNAME', 'VERIFY_JWT',
])
const reservedSecretPrefixes = [
  'SUPABASE_', 'PROJECT_', 'TECHNICAL_', 'JWT_', 'POSTGRES_', 'PG_', 'DENO_',
  'EDGE_RUNTIME_', 'TMP', 'XDG_', 'NODE_', 'LD_', 'HOST_AGENT_', 'KEY_AUTHORIZER_',
  'FERNET_', 'ENCRYPTION_', 'ALLOCATOR_',
]
const textEncoder = new TextEncoder()
const textDecoder = new TextDecoder()
const cgroupAdmission = new CgroupAdmissionController(MAX_CONCURRENT_GLOBAL)

type CachedCryptoKey = { secret: string; key: CryptoKey }
const jwtVerifyKeys = new Map<string, CachedCryptoKey>()
const hmacSignKeys = new Map<string, CachedCryptoKey>()

function evictTenantCaches(name: string): void {
  jwtVerifyKeys.delete(name)
  hmacSignKeys.delete(name)
  lastRedactionRefs.delete(name)
}

function getCachedEszip(key: string): Uint8Array | undefined {
  const hit = eszipBundles.get(key)
  if (!hit) return undefined
  if (hit.bytes.byteLength === 0) {
    eszipCacheBytes = Math.max(0, eszipCacheBytes - hit.size)
    eszipBundles.delete(key)
    return undefined
  }
  eszipBundles.delete(key)
  eszipBundles.set(key, hit)
  return hit.bytes
}

function evictCachedEszip(key: string, expectedBytes?: Uint8Array): void {
  const existing = eszipBundles.get(key)
  if (!existing) return
  if (expectedBytes && existing.bytes !== expectedBytes) return
  eszipCacheBytes = Math.max(0, eszipCacheBytes - existing.size)
  eszipBundles.delete(key)
}

function clearEszipCache(): void {
  eszipBundles.clear()
  eszipCacheBytes = 0
}

function maybeReclaimEszipCache(requestedMb: number, decision: CgroupAdmissionDecision): void {
  if (eszipCacheBytes <= 0) return
  if (decision.reason === 'memory_pressure') {
    clearEszipCache()
    return
  }
  const requestedBytes = requestedMb * 1024 * 1024
  if (decision.reason === 'insufficient_headroom' &&
    decision.headroomBytes !== null &&
    decision.headroomBytes + eszipCacheBytes >= requestedBytes) {
    clearEszipCache()
  }
}

function putCachedEszip(key: string, bytes: Uint8Array): void {
  const size = bytes.byteLength
  if (size <= 0 || size > MAX_ESZIP_CACHE_ENTRY_BYTES) return
  const existing = eszipBundles.get(key)
  if (existing) {
    eszipCacheBytes = Math.max(0, eszipCacheBytes - existing.size)
    eszipBundles.delete(key)
  }
  while (eszipCacheBytes + size > MAX_ESZIP_CACHE_BYTES && eszipBundles.size > 0) {
    const oldestKey = eszipBundles.keys().next().value
    if (!oldestKey) break
    const oldest = eszipBundles.get(oldestKey)
    if (oldest) eszipCacheBytes = Math.max(0, eszipCacheBytes - oldest.size)
    eszipBundles.delete(oldestKey)
  }
  eszipBundles.set(key, { bytes, size })
  eszipCacheBytes += size
}

type Projection = { project_ref: string; technical_name: string; project_uuid: string;
  anon_key: string; service_role_key: string; jwt_secret: string; network_allowlist?: string[]; edge_gateway_token?: string }
const gatewayTokenPattern = /^[0-9a-f]{64}$/

function fileStatSignature(info: Deno.FileInfo): string {
  return `${info.ino ?? 0}:${info.size}:${info.mtime?.getTime() ?? 0}`
}

async function canonicalProjection(name: string, ref: string): Promise<Projection> {
  const path = `/home/deno/tenant-config/${name}.json`
  let info: Deno.FileInfo
  try {
    info = await Deno.lstat(path)
  } catch (error) {
    parsedProjectionByPath.delete(path)
    evictTenantCaches(name)
    throw error
  }
  if (!info.isFile || info.isSymlink || info.size > 65536) {
    parsedProjectionByPath.delete(path)
    evictTenantCaches(name)
    throw new Error('Invalid lifecycle projection')
  }
  const sig = fileStatSignature(info)
  const cached = parsedProjectionByPath.get(path)
  if (cached && cached.sig === sig && cached.data.technical_name === name && cached.data.project_ref === ref) {
    parsedProjectionByPath.delete(path)
    parsedProjectionByPath.set(path, cached)
    return cached.data
  }
  const value = JSON.parse(await Deno.readTextFile(path))
  const required = ['project_ref', 'technical_name', 'project_uuid', 'anon_key', 'service_role_key', 'jwt_secret']
  const allowed = new Set([...required, 'network_allowlist', 'edge_gateway_token'])
  if (!value || typeof value !== 'object' || Array.isArray(value) ||
    Object.keys(value).some(key => !allowed.has(key)) ||
    required.some(key => typeof value[key] !== 'string' || !value[key] || value[key] !== value[key].trim()) ||
    value.project_ref !== ref || value.technical_name !== name || !uuidPattern.test(value.project_uuid)) {
    throw new Error('Invalid lifecycle projection')
  }
  if (value.edge_gateway_token !== undefined &&
    (typeof value.edge_gateway_token !== 'string' || !gatewayTokenPattern.test(value.edge_gateway_token))) {
    throw new Error('Invalid lifecycle projection')
  }
  externalNetworkHosts(value.network_allowlist ?? [])
  parsedProjectionByPath.delete(path)
  parsedProjectionByPath.set(path, { sig, data: value })
  if (parsedProjectionByPath.size > MAX_PARSED_CONTEXTS) {
    const oldest = parsedProjectionByPath.keys().next().value
    if (oldest && oldest !== path) parsedProjectionByPath.delete(oldest)
  }
  return value
}

const reservedFunctionNames = new Set([
  'main', 'secrets', 'logs', 'gc', 'config', 'health', 'versions',
  'templates', 'quotas', 'alerts', 'schedules',
])
const functionNamePattern = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/

type RuntimeLimits = { memory_limit_mb: number; worker_timeout_ms: number; max_concurrent_project: number }
type Tenant = { project: string; uuid: string; jwt_secret: string; revision: string; env: Record<string, string>; network_allowlist?: string[]; secrets?: Record<string, string>; public_functions?: string[]; limits?: RuntimeLimits }

function validatePublicFunctions(raw: unknown): string[] {
  if (raw === undefined) return []
  if (!Array.isArray(raw) || raw.length === 0 || raw.length > 128) throw new Error('Invalid context')
  const seen = new Set<string>()
  const result: string[] = []
  for (const item of raw) {
    if (typeof item !== 'string' || !functionNamePattern.test(item) || reservedFunctionNames.has(item) || seen.has(item)) {
      throw new Error('Invalid context')
    }
    seen.add(item)
    result.push(item)
  }
  return result
}

function validateSecrets(raw: unknown): Record<string, string> {
  if (raw === undefined) return {}
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('Invalid context')
  const entries = Object.entries(raw as Record<string, unknown>)
  if (entries.length === 0 || entries.length > 128) throw new Error('Invalid context')
  let totalBytes = 0
  const result: Record<string, string> = {}
  for (const [key, value] of entries) {
    const upper = key.toUpperCase()
    if (!secretNamePattern.test(key) || reservedSecretNames.has(upper) ||
        reservedSecretPrefixes.some((prefix) => upper.startsWith(prefix))) {
      throw new Error('Invalid context')
    }
    if (typeof value !== 'string' || !value || value.includes('\0')) throw new Error('Invalid context')
    const byteLen = textEncoder.encode(value).length
    if (byteLen > 8192) throw new Error('Invalid context')
    totalBytes += textEncoder.encode(key).length + byteLen
    if (totalBytes > 131072) throw new Error('Invalid context')
    result[key] = value
  }
  return result
}

function validateLimits(raw: unknown): RuntimeLimits {
  const defaults: RuntimeLimits = { memory_limit_mb: 150, worker_timeout_ms: 60000, max_concurrent_project: 2 }
  if (raw === undefined) return defaults
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('Invalid context')
  const obj = raw as Record<string, unknown>
  const allowed = new Set(['memory_limit_mb', 'worker_timeout_ms', 'max_concurrent_project'])
  if (Object.keys(obj).some((k) => !allowed.has(k)) || Object.keys(obj).length !== 3) {
    throw new Error('Invalid context')
  }
  const mem = obj.memory_limit_mb
  const timeout = obj.worker_timeout_ms
  const conc = obj.max_concurrent_project
  if (!Number.isInteger(mem) || (mem as number) < 64 || (mem as number) > 512) throw new Error('Invalid context')
  if (!Number.isInteger(timeout) || (timeout as number) < 1000 || (timeout as number) > 120000) throw new Error('Invalid context')
  if (!Number.isInteger(conc) || (conc as number) < 1 || (conc as number) > 8) throw new Error('Invalid context')
  return {
    memory_limit_mb: mem as number,
    worker_timeout_ms: timeout as number,
    max_concurrent_project: conc as number,
  }
}

function response(code: string, status: number): Response {
  return Response.json({ code, ...(code === 'service_disabled' ? { service: 'edge_functions' } : {}) }, { status })
}

async function tenantContext(name: string, uuid: string): Promise<Tenant | null> {
  const path = `/home/deno/runtime/tenants/${name}.json`
  let info: Deno.FileInfo
  try { info = await Deno.lstat(path) }
  catch (error) {
    parsedContextByPath.delete(path)
    evictTenantCaches(name)
    if (error instanceof Deno.errors.NotFound) return null
    throw error
  }
  if (!info.isFile || info.isSymlink || info.size > 262144) {
    parsedContextByPath.delete(path)
    evictTenantCaches(name)
    throw new Error('Invalid context')
  }
  const sig = fileStatSignature(info)
  const cached = parsedContextByPath.get(path)
  if (cached && cached.sig === sig && cached.data.project === name && cached.data.uuid === uuid) {
    parsedContextByPath.delete(path)
    parsedContextByPath.set(path, cached)
    return cached.data
  }
  const data = JSON.parse(await Deno.readTextFile(path))
  const allowedKeys = new Set([...fields, 'network_allowlist', 'secrets', 'public_functions', 'limits'])
  if (!data || typeof data !== 'object' || Array.isArray(data) ||
    Object.keys(data).some((key) => !allowedKeys.has(key)) || fields.some((key) => !(key in data)) ||
    data.project !== name || data.uuid !== uuid || typeof data.jwt_secret !== 'string' || !data.jwt_secret ||
    typeof data.revision !== 'string' || !/^[0-9a-f]{64}$/.test(data.revision) ||
    !data.env || Object.keys(data.env).length !== envFields.length ||
    envFields.some((key) => typeof data.env[key] !== 'string' || !data.env[key])) throw new Error('Invalid context')
  externalNetworkHosts(data.network_allowlist ?? [])
  validateSecrets(data.secrets)
  validatePublicFunctions(data.public_functions)
  validateLimits(data.limits)
  parsedContextByPath.delete(path)
  parsedContextByPath.set(path, { sig, data })
  if (parsedContextByPath.size > MAX_PARSED_CONTEXTS) {
    const oldest = parsedContextByPath.keys().next().value
    if (oldest && oldest !== path) parsedContextByPath.delete(oldest)
  }
  return data
}

function decode(value: string): Uint8Array {
  if (!/^[A-Za-z0-9_-]+$/.test(value)) throw new Error('Invalid encoding')
  return Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0))
}

async function getHmacKey(
  cache: Map<string, CachedCryptoKey>,
  cacheId: string,
  secret: string,
  usage: 'sign' | 'verify',
): Promise<CryptoKey> {
  const existing = cache.get(cacheId)
  if (existing && constantTimeEqual(existing.secret, secret)) {
    cache.delete(cacheId)
    cache.set(cacheId, existing)
    return existing.key
  }
  const key = await crypto.subtle.importKey(
    'raw',
    textEncoder.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    [usage],
  )
  cache.delete(cacheId)
  cache.set(cacheId, { secret, key })
  if (cache.size > MAX_PARSED_CONTEXTS) {
    const oldest = cache.keys().next().value
    if (oldest && oldest !== cacheId) cache.delete(oldest)
  }
  return key
}

async function authorized(request: Request, project: string, jwtSecret: string): Promise<boolean> {
  try {
    const bearer = request.headers.get('authorization')?.match(/^Bearer ([^\s]+)$/i)
    const parts = bearer?.[1].split('.')
    if (!parts || parts.length !== 3) return false
    const header = JSON.parse(textDecoder.decode(decode(parts[0])))
    if (header.alg !== 'HS256' || header.crit !== undefined) return false
    const key = await getHmacKey(jwtVerifyKeys, project, jwtSecret, 'verify')
    if (!await crypto.subtle.verify('HMAC', key, decode(parts[2]),
      textEncoder.encode(parts[0] + '.' + parts[1]))) return false
    const claims = JSON.parse(textDecoder.decode(decode(parts[1])))
    const now = Date.now() / 1000
    return Number.isFinite(claims.exp) && claims.exp > now &&
      (claims.nbf === undefined || (Number.isFinite(claims.nbf) && claims.nbf <= now)) &&
      ['anon', 'authenticated', 'service_role'].includes(claims.role)
  } catch { return false }
}

const MAX_LOGS_PER_PROJECT = 200
const MAX_LOG_PROJECTS = 200
const MAX_LOG_MESSAGE_LEN = 1024

interface LogEntry {
  id: string
  timestamp: string
  function_name: string
  level: string
  source: string
  message: string
  status?: number
  duration_ms?: number
  request_id?: string
}

const projectLogs = new Map<string, LogEntry[]>()
const projectSensitiveValues = new Map<string, string[]>()
const lastRedactionRefs = new Map<string, { tenant: Tenant; canonical?: Projection }>()
const uuidToProject = new Map<string, string>()

const tokenBytes = crypto.getRandomValues(new Uint8Array(32))
const eventIngestToken = Array.from(tokenBytes, (b) => b.toString(16).padStart(2, '0')).join('')
try {
  Deno.writeTextFileSync('/dev/shm/.edge-event-key', eventIngestToken)
} catch {
  // Event worker token delivery unavailable if /dev/shm is not writable.
}

function constantTimeEqual(a: string, b: string): boolean {
  if (a.length !== b.length || a.length === 0) return false
  let diff = 0
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i)
  return diff === 0
}

async function hmacHex(project: string, secret: string, message: string): Promise<string> {
  const key = await getHmacKey(hmacSignKeys, project, secret, 'sign')
  const sig = await crypto.subtle.sign('HMAC', key, textEncoder.encode(message))
  return Array.from(new Uint8Array(sig), (b) => b.toString(16).padStart(2, '0')).join('')
}

function registerTenantRedaction(project: string, uuid: string, tenant: Tenant, canonical?: Projection): void {
  const previous = lastRedactionRefs.get(project)
  if (previous && previous.tenant === tenant && previous.canonical === canonical && projectSensitiveValues.has(project)) {
    return
  }
  uuidToProject.set(uuid, project)
  const values = new Set<string>()
  const collect = (val: unknown) => {
    if (typeof val === 'string' && val.length >= 4 && val !== project && val !== uuid) values.add(val)
  }
  collect(tenant.jwt_secret)
  if (canonical) {
    collect(canonical.jwt_secret)
    collect(canonical.anon_key)
    collect(canonical.service_role_key)
    collect(canonical.edge_gateway_token)
  }
  for (const val of Object.values(tenant.secrets ?? {})) collect(val)
  for (const [key, val] of Object.entries(tenant.env ?? {})) {
    if (/SECRET|KEY|TOKEN|PASS/i.test(key)) collect(val)
    if (typeof val === 'string') {
      const m = val.match(/:\/\/[^:@\s]+:([^@\s]+)@/)
      if (m?.[1]) collect(m[1])
    }
  }
  projectSensitiveValues.set(project, Array.from(values).sort((a, b) => b.length - a.length))
  if (projectSensitiveValues.size > MAX_LOG_PROJECTS) {
    const oldest = projectSensitiveValues.keys().next().value
    if (oldest && oldest !== project) projectSensitiveValues.delete(oldest)
  }
  lastRedactionRefs.delete(project)
  lastRedactionRefs.set(project, { tenant, canonical })
  if (lastRedactionRefs.size > MAX_LOG_PROJECTS) {
    const oldest = lastRedactionRefs.keys().next().value
    if (oldest && oldest !== project) lastRedactionRefs.delete(oldest)
  }
}

function redactMessage(project: string, raw: string): string {
  let out = raw.replace(/[\r\n\t]+/g, ' ').trim()
  for (const secret of projectSensitiveValues.get(project) ?? []) {
    if (secret && out.includes(secret)) out = out.split(secret).join('[REDACTED]')
  }
  out = out
    .replace(/(postgres(?:ql)?:\/\/[^:@\s]+:)([^@\s]+)(@)/gi, '$1[REDACTED]$3')
    .replace(/(?<![A-Za-z0-9_-])Bearer\s+(?!Bearer(?:\s|$))\S+/gi, 'Bearer [REDACTED]')
    .replace(/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/g, '[REDACTED_JWT]')
    .replace(/\bsb_(?:secret|publishable)_[A-Za-z0-9_-]+\b/g, '[REDACTED_KEY]')
  if (out.length > MAX_LOG_MESSAGE_LEN) out = `${out.slice(0, MAX_LOG_MESSAGE_LEN - 3)}...`
  return out
}

function recordLog(
  project: string,
  functionName: string,
  level: string,
  source: string,
  rawMessage: string,
  extra?: { status?: number; duration_ms?: number; request_id?: string },
): void {
  const message = redactMessage(project, rawMessage)
  if (!message) return
  let entries = projectLogs.get(project)
  if (!entries) {
    entries = []
    projectLogs.set(project, entries)
    if (projectLogs.size > MAX_LOG_PROJECTS) {
      const oldest = projectLogs.keys().next().value
      if (oldest && oldest !== project) projectLogs.delete(oldest)
    }
  } else {
    projectLogs.delete(project)
    projectLogs.set(project, entries)
  }
  entries.push({
    id: crypto.randomUUID(),
    timestamp: new Date().toISOString(),
    function_name: functionName,
    level,
    source,
    message,
    ...extra,
  })
  if (entries.length > MAX_LOGS_PER_PROJECT) {
    entries.splice(0, entries.length - MAX_LOGS_PER_PROJECT)
  }
}

function parseEventTarget(rawPath: unknown): { project: string; functionName: string } | null {
  if (typeof rawPath !== 'string' || !rawPath) return null
  const match = rawPath.match(/\/code\/([^/]+)\/[0-9a-f]{64}\/([^/]+)/)
  if (!match) return null
  const key = match[1]
  const functionName = match[2]
  if (!functionNamePattern.test(functionName) || reservedFunctionNames.has(functionName)) return null
  const project = uuidToProject.get(key) ?? (projectPattern.test(key) ? key : '')
  if (!project) return null
  return { project, functionName }
}

async function handleEventIngest(request: Request): Promise<Response> {
  if (request.method !== 'POST') return new Response(null, { status: 405 })
  const forbiddenHeaders = [
    'x-forwarded-for', 'x-real-ip', 'x-project-name', 'x-project-uuid',
    'x-project-ref', 'x-gateway-admission', 'x-shared-token', 'authorization', 'apikey',
  ]
  if (forbiddenHeaders.some((name) => request.headers.has(name))) {
    return response('forbidden', 403)
  }
  if (!constantTimeEqual(request.headers.get('x-event-token') ?? '', eventIngestToken)) {
    return response('forbidden', 403)
  }
  let rawText = ''
  try {
    rawText = await request.text()
  } catch {
    return response('invalid_event_payload', 400)
  }
  if (rawText.length > 32768) return response('payload_too_large', 413)
  let payload: Record<string, unknown>
  try {
    const parsed = JSON.parse(rawText)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      return response('invalid_event_payload', 400)
    }
    payload = parsed as Record<string, unknown>
  } catch {
    return response('invalid_event_payload', 400)
  }
  const metadata = (payload.metadata && typeof payload.metadata === 'object' ? payload.metadata : {}) as Record<string, unknown>
  const body = (payload.event && typeof payload.event === 'object' ? payload.event : payload) as Record<string, unknown>
  const eventType = String(payload.event_type ?? payload.type ?? '')
  const target = parseEventTarget(metadata.service_path ?? payload.service_path)
  if (!target) return new Response(null, { status: 204 })

  if (eventType === 'Log') {
    const rawLevel = String(body.level ?? 'info').toLowerCase()
    const level = rawLevel.startsWith('warn') ? 'warn' : rawLevel.startsWith('err') ? 'error' : 'info'
    const msg = typeof body.msg === 'string' ? body.msg : JSON.stringify(body.msg ?? body)
    recordLog(target.project, target.functionName, level, 'worker', msg)
  } else if (eventType === 'Boot') {
    const bootTime = typeof body.boot_time === 'number' ? body.boot_time : '?'
    recordLog(target.project, target.functionName, 'info', 'boot', `Worker booted (${bootTime}ms)`)
  } else if (eventType === 'BootFailure') {
    recordLog(target.project, target.functionName, 'error', 'boot', String(body.msg ?? 'Worker boot failed'))
  } else if (eventType === 'UncaughtException') {
    recordLog(target.project, target.functionName, 'error', 'worker', String(body.exception ?? 'Uncaught exception'))
  } else if (eventType === 'Shutdown') {
    const reason = String(body.reason ?? 'Shutdown')
    if (reason !== 'EventLoopCompleted') {
      recordLog(target.project, target.functionName, 'warn', 'boot', `Worker shutdown: ${reason}`)
    }
  }
  return new Response(null, { status: 204 })
}

async function handleLogsRequest(request: Request, url: URL): Promise<Response> {
  if (request.method !== 'GET') return new Response(null, { status: 405 })
  const rejectedProxyHeaders = ['x-forwarded-for', 'x-real-ip', 'x-gateway-admission', 'authorization', 'apikey']
  if (rejectedProxyHeaders.some((name) => request.headers.has(name))) {
    return response('forbidden', 403)
  }
  const project = request.headers.get('x-project-name') ?? ''
  const ref = request.headers.get('x-project-ref') ?? ''
  if (!projectPattern.test(project) || !/^[a-z]{20}$/.test(ref) || url.searchParams.has('ref') || url.searchParams.has('name')) {
    return response('invalid_project_context', 400)
  }
  const tsHeader = request.headers.get('x-logs-timestamp') ?? ''
  const sigHeader = (request.headers.get('x-logs-signature') ?? '').toLowerCase()
  const ts = Number(tsHeader)
  if (!/^\d+$/.test(tsHeader) || !Number.isInteger(ts) || !/^[0-9a-f]{64}$/.test(sigHeader)) {
    return response('forbidden', 403)
  }
  const nowSec = Math.floor(Date.now() / 1000)
  if (Math.abs(nowSec - ts) > 30) return response('forbidden', 403)
  let canonical: Projection
  try {
    canonical = await canonicalProjection(project, ref)
  } catch {
    return response('tenant_configuration_unavailable', 503)
  }
  const uuid = canonical.project_uuid
  let tenant: Tenant | null
  try {
    tenant = await tenantContext(project, uuid)
  } catch {
    return response('tenant_configuration_unavailable', 503)
  }
  if (!tenant) return response('service_disabled', 404)
  const expectedSig = await hmacHex(project, canonical.jwt_secret, `edge-logs-v1\n${project}\n${uuid}\n${ref}\n${tsHeader}`)
  if (!constantTimeEqual(sigHeader, expectedSig)) return response('forbidden', 403)

  registerTenantRedaction(project, uuid, tenant, canonical)

  const fnFilter = url.searchParams.get('function') ?? ''
  if (fnFilter && (!functionNamePattern.test(fnFilter) || reservedFunctionNames.has(fnFilter))) {
    return response('invalid_function_name', 400)
  }
  const levelFilter = url.searchParams.get('level') ?? ''
  if (levelFilter && !['info', 'warn', 'error'].includes(levelFilter)) {
    return response('invalid_log_level', 400)
  }
  const limitRaw = url.searchParams.get('limit')
  let limit = 50
  if (limitRaw !== null && limitRaw !== '') {
    const parsed = Number(limitRaw)
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 200) return response('invalid_limit', 400)
    limit = parsed
  }

  const all = projectLogs.get(project) ?? []
  const logs: LogEntry[] = []
  for (let i = all.length - 1; i >= 0 && logs.length < limit; i--) {
    const entry = all[i]
    if (fnFilter && entry.function_name !== fnFilter) continue
    if (levelFilter && entry.level !== levelFilter) continue
    logs.push({ ...entry, message: redactMessage(project, entry.message) })
  }
  return Response.json({ logs }, { headers: { 'cache-control': 'no-store' } })
}

const QUEUE_PER_PROJECT = 16
const QUEUE_GLOBAL = 64
const QUEUE_MAX_WAIT_MS = 10000
const SWEEP_INTERVAL_MS = 100
const SWEEP_REPLY_TIMEOUT_MS = 50
const DISPATCH_GUARD_MS = 20
const IDLE_GRACE_MS = 25
// Keep 24 global concurrent workers safely within the 128 MiB /tmp tmpfs (24 * 5 MiB = 120 MiB).
const TMPFS_QUOTA_BYTES = 5 * 1024 * 1024

type Admission = 'admitted' | 'aborted' | 'rejected' | 'timeout'
type Waiter = { project: string; cap: number; globalCap: number; signal: AbortSignal | null; finish: (result: Admission) => void }
type UserWorker = { key: string; fetch(request: Request): Promise<Response> }
type Isolate = { free: () => void }
type UserWorkersControl = {
  create(options: Record<string, unknown>): Promise<UserWorker>
  tryCleanupIdleWorkers(timeoutMs: number): Promise<number>
  terminate?(key: string, force?: boolean): Promise<boolean>
  memStats(): Promise<Record<string, unknown>>
}
const userWorkers = () => (EdgeRuntime.userWorkers as unknown as UserWorkersControl)
const waiters: Waiter[] = []
const queuedByProject = new Map<string, number>()
const liveIsolates = new Map<string, Isolate>()
let sweepInFlight: Promise<void> | null = null
let sweepInterval: ReturnType<typeof setInterval> | 0 = 0
let settleTimer = 0
let retryTimer = 0
let sweepNotBefore = 0
let dispatching = 0
let upgradedAlive = 0
let wsNegotiating = 0

function isWebSocketUpgradeRequest(request: Request): boolean {
  if (request.method !== 'GET') return false
  const upgrade = (request.headers.get('upgrade') ?? '').toLowerCase()
  if (!upgrade.split(',').some((token) => token.trim() === 'websocket')) return false
  const connection = (request.headers.get('connection') ?? '').toLowerCase()
  if (!connection.split(',').some((token) => token.trim() === 'upgrade')) return false
  if ((request.headers.get('sec-websocket-version') ?? '').trim() !== '13') return false
  const key = (request.headers.get('sec-websocket-key') ?? '').trim()
  return /^[A-Za-z0-9+/]{22}==$/.test(key)
}

function hasCapacity(project: string, cap: number, globalCap = MAX_CONCURRENT_GLOBAL): boolean {
  return totalRunning < Math.min(MAX_CONCURRENT_GLOBAL, globalCap) && (running.get(project) ?? 0) < cap
}

function takeSlot(project: string): void {
  totalRunning++
  running.set(project, (running.get(project) ?? 0) + 1)
}

function pump(): void {
  for (const waiter of [...waiters]) {
    if (hasCapacity(waiter.project, waiter.cap, waiter.globalCap)) waiter.finish(waiter.signal?.aborted ? 'aborted' : 'admitted')
  }
}

function acquireSlot(project: string, cap: number, globalCap: number, signal: AbortSignal | null): Promise<Admission> {
  if (hasCapacity(project, cap, globalCap)) {
    takeSlot(project)
    return Promise.resolve('admitted')
  }
  if (QUEUE_PER_PROJECT === 0 || (queuedByProject.get(project) ?? 0) >= QUEUE_PER_PROJECT || waiters.length >= QUEUE_GLOBAL) {
    return Promise.resolve('rejected')
  }
  return new Promise((resolve) => {
    const waiter: Waiter = { project, cap, globalCap, signal, finish: () => {} }
    const finish = (result: Admission) => {
      const index = waiters.indexOf(waiter)
      if (index < 0) return
      waiters.splice(index, 1)
      clearTimeout(timer)
      signal?.removeEventListener('abort', onAbort)
      const remaining = (queuedByProject.get(project) ?? 1) - 1
      if (remaining > 0) queuedByProject.set(project, remaining)
      else queuedByProject.delete(project)
      if (result === 'admitted') takeSlot(project)
      resolve(result)
    }
    const onAbort = () => finish('aborted')
    const timer = setTimeout(() => finish('timeout'), QUEUE_MAX_WAIT_MS)
    waiter.finish = finish
    waiters.push(waiter)
    queuedByProject.set(project, (queuedByProject.get(project) ?? 0) + 1)
    // The runtime never aborts this signal for a client that gives up while queued; the wait limit expires it.
    if (signal?.aborted) finish('aborted')
    else signal?.addEventListener('abort', onAbort, { once: true })
  })
}

function releaseSlot(project: string): void {
  totalRunning--
  const count = (running.get(project) ?? 1) - 1
  if (count) running.set(project, count)
  else running.delete(project)
  pump()
}

async function createIsolate(options: Record<string, unknown>): Promise<UserWorker> {
  dispatching++
  try {
    return await userWorkers().create(options)
  } catch (error) {
    dispatching--
    throw error
  }
}

function sendToIsolate(worker: UserWorker, request: Request): Promise<Response> {
  let fetching: Promise<Response>
  try {
    fetching = worker.fetch(request)
  } catch (error) {
    dispatching--
    throw error
  }
  setTimeout(() => {
    dispatching--
  }, DISPATCH_GUARD_MS)
  return fetching
}

function forgetEndedIsolates(stats: Record<string, unknown>): void {
  for (const [key, isolate] of [...liveIsolates]) {
    if (key in stats) continue
    isolate.free()
  }
}

function cleanupKeepsLiveWebSockets(): boolean {
  return typeof userWorkers().terminate === 'function'
}

async function runSweep(): Promise<void> {
  const started = Date.now()
  let reaped = 0
  let stats: Record<string, unknown>
  try {
    if (cleanupKeepsLiveWebSockets() || (upgradedAlive === 0 && wsNegotiating === 0)) {
      reaped = await userWorkers().tryCleanupIdleWorkers(SWEEP_REPLY_TIMEOUT_MS)
    }
    stats = await userWorkers().memStats()
  } catch {
    return
  }
  const finished = Date.now()
  if (!stats || typeof stats !== 'object') return
  forgetEndedIsolates(stats)
  if (finished - started >= SWEEP_REPLY_TIMEOUT_MS) {
    sweepNotBefore = Date.now() + 200
  } else if (reaped > 0 && liveIsolates.size > 0) {
    sweepLater(10)
  }
}

function sweep(): Promise<void> {
  if (sweepInFlight) return sweepInFlight
  if (liveIsolates.size === 0 || dispatching > 0) return Promise.resolve()
  if (Date.now() < sweepNotBefore) {
    sweepLater(sweepNotBefore - Date.now())
    return Promise.resolve()
  }
  sweepInFlight = runSweep()
  const current = sweepInFlight
  void current.finally(() => {
    if (sweepInFlight === current) sweepInFlight = null
  }).catch(() => {})
  return current
}

function ensureSweepRunning(): void {
  if (sweepInterval || liveIsolates.size === 0) return
  sweepInterval = setInterval(() => {
    if (liveIsolates.size === 0) {
      stopSweepIfIdle()
      return
    }
    void sweep()
  }, SWEEP_INTERVAL_MS)
}

function stopSweepIfIdle(): void {
  if (liveIsolates.size > 0) return
  if (sweepInterval) {
    clearInterval(sweepInterval)
    sweepInterval = 0
  }
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = 0
  }
  if (settleTimer) {
    clearTimeout(settleTimer)
    settleTimer = 0
  }
}

function sweepLater(delayMs: number): void {
  if (retryTimer || liveIsolates.size === 0) return
  retryTimer = setTimeout(() => {
    retryTimer = 0
    void sweep()
  }, delayMs)
}

function responseEnded(): void {
  if (settleTimer || liveIsolates.size === 0) return
  settleTimer = setTimeout(() => {
    settleTimer = 0
    void sweep()
  }, IDLE_GRACE_MS + 5)
}

function saturated(): Response {
  return Response.json({ code: 'function_concurrency_limit' }, { status: 429, headers: { 'retry-after': '1' } })
}

function memoryOverloaded(): Response {
  return Response.json({ code: 'memory_pressure' }, { status: 503, headers: { 'retry-after': '1' } })
}

function logMemoryPressure(project: string, name: string, request: Request, requestedMb: number, decision: CgroupAdmissionDecision): void {
  const reqId = (request.headers.get('x-request-id') ?? '').trim().slice(0, 128)
  const snap = decision.snapshot
  const message =
    `Memory admission shed (${decision.reason}): requested=${requestedMb}MiB ` +
    `used=${snap.effectiveUsedBytes ?? 'n/a'} ceiling=${snap.ceilingBytes ?? 'max'} ` +
    `headroom=${decision.headroomBytes ?? 'n/a'} maxGlobal=${decision.derivedMaxGlobal}/${MAX_CONCURRENT_GLOBAL} ` +
    `psiSome=${snap.someAvg10 ?? 'n/a'} psiFull=${snap.fullAvg10 ?? 'n/a'}`
  recordLog(project, name, 'warn', 'worker', message, { status: 503, ...(reqId ? { request_id: reqId } : {}) })
}

async function inspectServiceArtifacts(servicePath: string): Promise<
  | { kind: 'ok'; importMapPath: string | null; eszipPath?: string; eszipSig?: string }
  | { kind: 'not_found' }
  | { kind: 'unavailable' }
> {
  const eszipPath = `${servicePath}/bundle.eszip`
  const [indexResult, eszipResult] = await Promise.allSettled([
    Deno.stat(`${servicePath}/index.ts`),
    Deno.lstat(eszipPath),
  ])
  if (indexResult.status === 'rejected') return { kind: 'not_found' }
  if (eszipResult.status === 'fulfilled') {
    const eszipInfo = eszipResult.value
    if (!eszipInfo.isFile || eszipInfo.isSymlink || eszipInfo.size <= 0 || eszipInfo.size > 33554432) {
      return { kind: 'unavailable' }
    }
    return { kind: 'ok', importMapPath: null, eszipPath, eszipSig: fileStatSignature(eszipInfo) }
  }
  if (!(eszipResult.reason instanceof Deno.errors.NotFound)) {
    return { kind: 'unavailable' }
  }
  try {
    const info = await Deno.lstat(`${servicePath}/deno.json`)
    if (!info.isFile || info.isSymlink) return { kind: 'unavailable' }
    return { kind: 'ok', importMapPath: `${servicePath}/deno.json` }
  } catch (error) {
    if (!(error instanceof Deno.errors.NotFound)) return { kind: 'unavailable' }
    return { kind: 'ok', importMapPath: null }
  }
}

Deno.serve(async (request: Request) => {
  const url = new URL(request.url)
  if (url.pathname === '/__health') return Response.json({ status: 'ok' })
  if (url.pathname === '/__event-ingest') return await handleEventIngest(request)
  if (url.pathname === '/__logs') return await handleLogsRequest(request, url)
  const project = request.headers.get('x-project-name') ?? ''
  const ref = request.headers.get('x-project-ref') ?? ''
  if (!projectPattern.test(project) || !/^[a-z]{20}$/.test(ref) || url.searchParams.has('ref') || url.searchParams.has('name')) {
    return response('invalid_project_context', 400)
  }
  let canonical: Projection
  try { canonical = await canonicalProjection(project, ref) }
  catch { return response('tenant_configuration_unavailable', 503) }
  if (canonical.edge_gateway_token) {
    const providedGatewayToken = request.headers.get('x-edge-gateway-token') ?? ''
    if (!providedGatewayToken || !constantTimeEqual(providedGatewayToken, canonical.edge_gateway_token)) {
      return response('forbidden', 403)
    }
  }
  const uuid = canonical.project_uuid
  let tenant: Tenant | null
  try { tenant = await tenantContext(project, uuid) }
  catch { return response('tenant_configuration_unavailable', 503) }
  if (!tenant) return response('service_disabled', 404)
  let name: string
  try { name = decodeURIComponent(url.pathname.split('/')[1]) }
  catch { return response('invalid_function_name', 400) }
  if (!functionNamePattern.test(name) || reservedFunctionNames.has(name)) return response('invalid_function_name', 400)
  const isPublic = Array.isArray(tenant.public_functions) && tenant.public_functions.includes(name)
  const apiKey = request.headers.get('apikey') ?? ''
  if (isPublic) {
    if (apiKey !== '' && apiKey !== canonical.anon_key && apiKey !== canonical.service_role_key) {
      return response('invalid_api_key', 403)
    }
  } else {
    if (apiKey !== canonical.anon_key && apiKey !== canonical.service_role_key) {
      return response('invalid_api_key', 403)
    }
    if (!await authorized(request, tenant.project, canonical.jwt_secret)) return response('invalid_jwt', 401)
  }
  const servicePath = `/home/deno/runtime/code/${uuid}/${tenant.revision}/${name}`
  const artifacts = await inspectServiceArtifacts(servicePath)
  if (artifacts.kind === 'not_found') return response('function_not_found', 404)
  if (artifacts.kind === 'unavailable') return response('tenant_configuration_unavailable', 503)
  const importMapPath = artifacts.importMapPath
  let maybeEszip: Uint8Array | undefined
  let eszipKey: string | undefined
  if (artifacts.eszipPath && artifacts.eszipSig) {
    eszipKey = `${artifacts.eszipPath}:${artifacts.eszipSig}`
    maybeEszip = getCachedEszip(eszipKey)
    if (!maybeEszip) {
      try {
        const loaded = await Deno.readFile(artifacts.eszipPath)
        putCachedEszip(eszipKey, loaded)
        maybeEszip = loaded
      } catch {
        return response('tenant_configuration_unavailable', 503)
      }
    }
  }
  const limits = validateLimits(tenant.limits)
  const preAdmission = await cgroupAdmission.evaluate(limits.memory_limit_mb, totalRunning)
  if (!preAdmission.admit && preAdmission.reason !== 'cgroup_concurrency_limit') {
    maybeReclaimEszipCache(limits.memory_limit_mb, preAdmission)
    logMemoryPressure(project, name, request, limits.memory_limit_mb, preAdmission)
    return memoryOverloaded()
  }
  const effectiveMaxGlobal = preAdmission.derivedMaxGlobal
  const admission = await acquireSlot(project, limits.max_concurrent_project, effectiveMaxGlobal, request.signal)
  if (admission !== 'admitted') {
    const reqId = (request.headers.get('x-request-id') ?? '').trim().slice(0, 128)
    recordLog(
      project,
      name,
      'warn',
      'worker',
      admission === 'aborted'
        ? 'Cancelled while waiting for a concurrency slot'
        : `Saturation: concurrency limit reached (${running.get(project) ?? 0}/${limits.max_concurrent_project} project, ${totalRunning}/${effectiveMaxGlobal} global); queue ${admission === 'timeout' ? 'wait exceeded' : 'full'}`,
      { status: admission === 'aborted' ? 499 : 429, ...(reqId ? { request_id: reqId } : {}) },
    )
    if (admission === 'aborted') return new Response(null, { status: 499 })
    return saturated()
  }
  const wsCandidate = isWebSocketUpgradeRequest(request)
  let upgraded = false
  let negotiating = false
  let released = false
  let isolateKey = ''
  let safety: ReturnType<typeof setTimeout> | 0 = 0
  const clearSafety = () => {
    if (safety) {
      clearTimeout(safety)
      safety = 0
    }
  }
  const release = () => {
    if (released) return
    released = true
    clearSafety()
    if (isolateKey) {
      liveIsolates.delete(isolateKey)
      stopSweepIfIdle()
    }
    if (upgraded) {
      upgraded = false
      upgradedAlive--
    }
    if (negotiating) {
      negotiating = false
      wsNegotiating--
    }
    releaseSlot(project)
  }
  const armSafety = () => {
    clearSafety()
    if (!released) {
      safety = setTimeout(release, limits.worker_timeout_ms + 5000)
    }
  }
  const isolate: Isolate = { free: release }
  armSafety()
  registerTenantRedaction(project, uuid, tenant, canonical)
  const startedAt = Date.now()
  try {
    const permissions = await workerPermissions(project, tenant.network_allowlist ?? [], tenant.env.SUPABASE_DB_URL, servicePath, uuid)
    // Async work (eszip read, queue wait, sweep, DNS) may span a lifecycle mutation; always recheck before boot.
    const [recheckedTenant, recheckedCanonical] = await Promise.all([
      tenantContext(project, uuid),
      canonicalProjection(project, ref),
    ])
    if (recheckedTenant?.revision !== tenant.revision ||
      (recheckedCanonical !== canonical && JSON.stringify(recheckedCanonical) !== JSON.stringify(canonical))) {
      release()
      return response('service_disabled', 404)
    }
    const postAdmission = await cgroupAdmission.evaluate(limits.memory_limit_mb, Math.max(0, totalRunning - 1))
    if (!postAdmission.admit && postAdmission.reason !== 'cgroup_concurrency_limit') {
      maybeReclaimEszipCache(limits.memory_limit_mb, postAdmission)
      logMemoryPressure(project, name, request, limits.memory_limit_mb, postAdmission)
      release()
      return memoryOverloaded()
    }
    const baseEnv = { ...tenant.env, PROJECT_REF: ref, TECHNICAL_PROJECT_NAME: project,
      SUPABASE_PUBLIC_URL: new URL(tenant.env.SUPABASE_PUBLIC_URL).origin + '/' + ref }
    const workerEnv = { ...tenant.env, ...(tenant.secrets ?? {}), ...baseEnv }
    const supervisorContext = wsCandidate
      ? { cleanupIdleGraceMs: IDLE_GRACE_MS }
      : { cleanupIdleGraceMs: IDLE_GRACE_MS, requestAbsentTimeoutMs: IDLE_GRACE_MS }
    if (wsCandidate) {
      negotiating = true
      wsNegotiating++
      if (sweepInFlight) await sweepInFlight.catch(() => {})
    }
    if (released) return response('function_execution_failed', 500)
    let worker: UserWorker
    try {
      worker = await createIsolate({
        servicePath, memoryLimitMb: limits.memory_limit_mb, workerTimeoutMs: limits.worker_timeout_ms,
        noModuleCache: false, forceCreate: true, importMapPath: maybeEszip ? null : importMapPath,
        ...(maybeEszip ? { maybeEszip } : {}),
        envVars: Object.entries(workerEnv),
        permissions,
        tmpFsConfig: { quota: TMPFS_QUOTA_BYTES },
        context: { supervisor: supervisorContext },
      })
    } finally {
      if (eszipKey && maybeEszip && maybeEszip.byteLength === 0) {
        evictCachedEszip(eszipKey, maybeEszip)
      }
    }
    isolateKey = worker.key
    if (released) {
      dispatching--
      void userWorkers().terminate?.(isolateKey, true).catch(() => {})
      return response('function_execution_failed', 500)
    }
    liveIsolates.set(isolateKey, isolate)
    ensureSweepRunning()
    const result = await sendToIsolate(worker, request)
    if (released) {
      void result.body?.cancel().catch(() => {})
      void userWorkers().terminate?.(isolateKey, true).catch(() => {})
      return response('function_execution_failed', 500)
    }
    if (wsCandidate && result.status === 101 && !released) {
      clearSafety()
      upgraded = true
      upgradedAlive++
    }
    if (negotiating) {
      negotiating = false
      wsNegotiating--
    }
    const durationMs = Date.now() - startedAt
    const level = result.status >= 500 ? 'error' : result.status >= 400 ? 'warn' : 'info'
    recordLog(project, name, level, 'invocation', `${request.method} ${url.pathname} -> ${result.status}`, {
      status: result.status,
      duration_ms: durationMs,
    })
    if (result.status === 101) {
      if (!upgraded) responseEnded()
      return result
    }
    if (!result.body) {
      responseEnded()
      return result
    }
    clearSafety()
    const headers = new Headers(result.headers)
    if (headers.get('content-type')?.toLowerCase().includes('text/event-stream') && !headers.has('x-accel-buffering')) {
      headers.set('x-accel-buffering', 'no')
    }
    const reader = result.body.getReader()
    let streamFinished = false
    const onAbort = () => {
      finishStream()
      void reader.cancel().catch(() => {})
    }
    const finishStream = () => {
      if (streamFinished) return
      streamFinished = true
      request.signal?.removeEventListener('abort', onAbort)
      if (!released) armSafety()
      responseEnded()
    }
    if (request.signal?.aborted) {
      onAbort()
    } else {
      request.signal?.addEventListener('abort', onAbort, { once: true })
    }
    const body = new ReadableStream({
      async pull(controller) {
        try {
          const chunk = await reader.read()
          if (chunk.done) {
            finishStream()
            controller.close()
          } else controller.enqueue(chunk.value)
        } catch (error) {
          recordLog(project, name, 'error', 'worker', error instanceof Error ? error.message : 'Stream read error')
          finishStream()
          controller.error(error)
        }
      },
      cancel(reason) {
        finishStream()
        return reader.cancel(reason)
      },
    })
    return new Response(body, { status: result.status, statusText: result.statusText, headers })
  } catch (error) {
    if (released && isolateKey) {
      void userWorkers().terminate?.(isolateKey, true).catch(() => {})
    }
    release()
    const message = error instanceof Error ? error.message : 'Edge function failed to start or complete'
    recordLog(project, name, 'error', 'boot', message, { status: 500, duration_ms: Date.now() - startedAt })
    console.error('Edge function failed to start or complete')
    return response('function_execution_failed', 500)
  }
})
