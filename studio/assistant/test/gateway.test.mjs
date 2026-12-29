import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, createHmac } from 'node:crypto'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import https from 'node:https'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { gateway } from '../gateway.mjs'

const GATEWAY_SECRET = '1'.repeat(64)
const EXECUTION_SECRET = '5'.repeat(64)
const SCOPE = { ref: 'abcdefghijklmnopqrst', userToken: 'v1.synthetic-user-token.' + 'z'.repeat(40) }

function createTlsMaterial(t) {
  const dir = mkdtempSync(path.join(tmpdir(), 'assistant-gw-tls-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const caKey = path.join(dir, 'ca.key')
  const caCert = path.join(dir, 'ca.pem')
  const serverKey = path.join(dir, 'server.key')
  const serverCsr = path.join(dir, 'server.csr')
  const serverCert = path.join(dir, 'server.pem')
  const extFile = path.join(dir, 'server.ext')
  writeFileSync(extFile, 'basicConstraints=critical,CA:FALSE\nsubjectAltName=DNS:nginx\n')
  execFileSync('openssl', [
    'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-sha256', '-days', '1',
    '-subj', '/CN=assistant-test-ca',
    '-addext', 'basicConstraints=critical,CA:TRUE',
    '-addext', 'keyUsage=critical,keyCertSign,cRLSign',
    '-keyout', caKey, '-out', caCert,
  ], { stdio: 'pipe' })
  execFileSync('openssl', [
    'req', '-nodes', '-new', '-newkey', 'rsa:2048', '-sha256',
    '-subj', '/CN=nginx', '-keyout', serverKey, '-out', serverCsr,
  ], { stdio: 'pipe' })
  execFileSync('openssl', [
    'x509', '-req', '-in', serverCsr, '-CA', caCert, '-CAkey', caKey,
    '-CAcreateserial', '-days', '1', '-sha256', '-extfile', extFile, '-out', serverCert,
  ], { stdio: 'pipe' })
  return { ca: readFileSync(caCert), cert: readFileSync(serverCert), key: readFileSync(serverKey) }
}

async function startMockGateway(t, tls) {
  const received = []
  const server = https.createServer({ cert: tls.cert, key: tls.key, minVersion: 'TLSv1.2' }, (req, res) => {
    const chunks = []
    req.on('data', chunk => chunks.push(chunk))
    req.on('end', () => {
      received.push({ method: req.method, url: req.url, headers: req.headers, body: Buffer.concat(chunks).toString('utf8') })
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end('{}')
    })
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(async () => { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)) })
  return { received, endpoint: { hostname: '127.0.0.1', port: server.address().port, servername: 'nginx' } }
}

test('gateway signs execution proof only for sql and privileges with the dedicated secret', async t => {
  const tls = createTlsMaterial(t)
  const { received, endpoint } = await startMockGateway(t, tls)
  const call = gateway(GATEWAY_SECRET, tls.ca, EXECUTION_SECRET, endpoint)

  for (const [action, payload] of [
    ['context', undefined],
    ['schema', undefined],
    ['security', { tables: ['items'] }],
    ['rows', { table: 'items', limit: 1 }],
    ['functions', undefined],
    ['execute', { name: 'fn' }],
  ]) {
    await call(SCOPE, action, payload)
    const req = received.at(-1)
    assert.equal(req.headers['x-assistant-execution-proof'], undefined)
    assert.equal(req.headers['x-assistant-execution-timestamp'], undefined)
    assert.equal(req.headers['x-assistant-execution-nonce'], undefined)
  }

  for (const [action, payload] of [
    ['sql', { sql: 'DELETE FROM public.items' }],
    ['privileges', { operation: 'grant', tables: ['items'], role: 'authenticated', privileges: ['SELECT'] }],
  ]) {
    await call(SCOPE, action, payload)
    const req = received.at(-1)
    const ts = req.headers['x-assistant-execution-timestamp']
    const nonce = req.headers['x-assistant-execution-nonce']
    const proof = req.headers['x-assistant-execution-proof']
    assert.match(ts, /^[1-9][0-9]*$/)
    assert.match(nonce, /^[0-9a-f]{32}$/)
    assert.match(proof, /^[0-9a-f]{64}$/)
    const bodyHash = createHash('sha256').update(req.body).digest('hex')
    const canonical = [`assistant-${action}-execution-v1`, SCOPE.ref, SCOPE.userToken, ts, nonce, bodyHash].join('\n')
    const expected = createHmac('sha256', EXECUTION_SECRET).update(canonical).digest('hex')
    const forged = createHmac('sha256', GATEWAY_SECRET).update(canonical).digest('hex')
    assert.equal(proof, expected)
    assert.notEqual(proof, forged)
  }
})

test('gateway rejects missing, malformed, or reused execution secret on privileged actions', async t => {
  const tls = createTlsMaterial(t)
  const { received, endpoint } = await startMockGateway(t, tls)
  for (const badSecret of [undefined, 'bad', 'A'.repeat(64), GATEWAY_SECRET]) {
    const call = gateway(GATEWAY_SECRET, tls.ca, badSecret, endpoint)
    await assert.rejects(() => call(SCOPE, 'sql', { sql: 'DELETE FROM public.items' }))
    await assert.rejects(() => call(SCOPE, 'privileges', { operation: 'grant' }))
    await call(SCOPE, 'schema', undefined)
  }
  assert.equal(received.length, 4)
})
