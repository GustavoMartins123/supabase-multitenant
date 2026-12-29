import { createHash } from 'node:crypto'
import { readFileSync, watch } from 'node:fs'
import { dirname } from 'node:path'
import { createSecureContext } from 'node:tls'

function fingerprintMaterial(cert, key) {
  const hash = createHash('sha256')
  hash.update(cert)
  hash.update('\0')
  hash.update(key)
  return hash.digest('hex')
}

function logEvent(stream, payload) {
  stream.write(`${JSON.stringify({ timestamp: new Date().toISOString(), ...payload })}\n`)
}

export function watchTlsContext(server, options) {
  const {
    certFile,
    keyFile,
    minVersion = 'TLSv1.2',
    intervalMs = 5000,
    stdout = process.stdout,
    stderr = process.stderr,
  } = options

  let lastFingerprint = null
  try {
    const initialCert = readFileSync(certFile)
    const initialKey = readFileSync(keyFile)
    lastFingerprint = fingerprintMaterial(initialCert, initialKey)
  } catch {
    lastFingerprint = null
  }

  let closed = false

  function reloadNow() {
    if (closed) return false
    let cert
    let key
    try {
      cert = readFileSync(certFile)
      key = readFileSync(keyFile)
    } catch (err) {
      logEvent(stderr, {
        event: 'tls_context_reload_failed',
        certFile,
        keyFile,
        error: err?.code || err?.message || 'tls_read_error',
      })
      return false
    }
    const fingerprint = fingerprintMaterial(cert, key)
    if (fingerprint === lastFingerprint) return false
    try {
      // Validate the full cert/key pair before swapping the active server context.
      createSecureContext({ key, cert, minVersion })
      server.setSecureContext({ key, cert, minVersion })
      lastFingerprint = fingerprint
      logEvent(stdout, {
        event: 'tls_context_reloaded',
        certFile,
        keyFile,
        fingerprint,
      })
      return true
    } catch (err) {
      logEvent(stderr, {
        event: 'tls_context_reload_failed',
        certFile,
        keyFile,
        error: err?.code || err?.message || 'invalid_tls_material',
      })
      return false
    }
  }

  const watchers = []
  for (const dir of new Set([dirname(certFile), dirname(keyFile)])) {
    try {
      const watcher = watch(dir, { persistent: false }, () => { reloadNow() })
      watcher.on('error', () => {})
      watchers.push(watcher)
    } catch {
      // Rely on periodic checks when filesystem notifications are unavailable.
    }
  }

  const timer = intervalMs > 0 ? setInterval(() => { reloadNow() }, intervalMs) : null
  if (timer) timer.unref()

  return {
    reloadNow,
    close() {
      closed = true
      if (timer) clearInterval(timer)
      for (const watcher of watchers) {
        try { watcher.close() } catch {}
      }
    },
  }
}
