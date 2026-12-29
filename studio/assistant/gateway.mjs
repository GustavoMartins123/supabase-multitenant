import { createHash, createHmac, randomBytes } from 'node:crypto'
import https from 'node:https'
import { AssistantToolError } from './errors.mjs'

export function gateway(secret, ca, executionSecret, options = {}) {
  const { hostname = 'nginx', port = 443, servername = 'nginx' } = options
  return async (scope, action, payload, signal) => {
    if (!['context', 'schema', 'security', 'rows', 'functions', 'execute', 'sql', 'privileges'].includes(action)) throw new Error('Unknown assistant tool')
    const target = `/_internal/assistant/${scope.ref}/${action}`
    const method = payload === undefined ? 'GET' : 'POST'
    const body = payload === undefined ? '' : JSON.stringify(payload)
    const bodyHash = createHash('sha256').update(body).digest('hex')
    const timestamp = Math.floor(Date.now() / 1000)
    const nonce = randomBytes(16).toString('hex')
    const canonical = ['internal-hmac-v1', 'studio-assistant', method, target, timestamp, nonce, bodyHash].join('\n')
    const headers = {
      'Content-Type': 'application/json', 'X-Internal-Version': 'internal-hmac-v1', 'X-Internal-Service': 'studio-assistant',
      'X-Internal-Timestamp': String(timestamp), 'X-Internal-Nonce': nonce,
      'X-Internal-Signature': createHmac('sha256', secret).update(canonical).digest('hex'), 'X-Assistant-User-Token': scope.userToken,
    }
    if (action === 'sql' || action === 'privileges') {
      if (typeof executionSecret !== 'string' || !/^[0-9a-f]{64}$/.test(executionSecret)) {
        throw new Error('Assistant execution secret is not configured')
      }
      if (executionSecret === secret) {
        throw new Error('Assistant execution secret must be distinct from gateway key')
      }
      const executionTimestamp = String(Math.floor(Date.now() / 1000))
      const executionNonce = randomBytes(16).toString('hex')
      const executionCanonical = [
        `assistant-${action}-execution-v1`,
        scope.ref,
        scope.userToken,
        executionTimestamp,
        executionNonce,
        bodyHash,
      ].join('\n')
      headers['X-Assistant-Execution-Timestamp'] = executionTimestamp
      headers['X-Assistant-Execution-Nonce'] = executionNonce
      headers['X-Assistant-Execution-Proof'] = createHmac('sha256', executionSecret).update(executionCanonical).digest('hex')
    }
    return new Promise((resolve, reject) => {
      const request = https.request({ hostname, port, path: target, method, ca, servername,
        rejectUnauthorized: true, signal, headers, timeout: 35_000 }, response => {
        const chunks = []; let size = 0
        response.on('data', chunk => { size += chunk.length; if (size > 1_000_000) response.destroy(new Error('Assistant tool response exceeds limit')); else chunks.push(chunk) })
        response.on('error', () => reject(new Error('Assistant tool response interrupted')))
        response.on('end', () => {
          if (response.statusCode !== 200) {
            let detail
            try { detail = JSON.parse(Buffer.concat(chunks).toString('utf8')).detail } catch {}
            return reject(new AssistantToolError(response.statusCode, detail))
          }
          try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))) } catch { reject(new Error('Invalid assistant tool response')) }
        })
      })
      request.on('timeout', () => request.destroy(new Error('Assistant tool timed out')))
      request.on('error', () => reject(new Error('Assistant gateway request failed')))
      request.end(body)
    })
  }
}
