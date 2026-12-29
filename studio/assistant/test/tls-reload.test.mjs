import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:https'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Writable } from 'node:stream'
import tls from 'node:tls'
import { watchTlsContext } from '../tls.mjs'

function makeCertPair(dir, cn, prefix) {
  const keyPath = join(dir, `${prefix}.key`)
  const certPath = join(dir, `${prefix}.pem`)
  execFileSync('openssl', [
    'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-sha256',
    '-days', '2',
    '-subj', `/CN=${cn}`,
    '-addext', `subjectAltName=DNS:${cn}`,
    '-keyout', keyPath,
    '-out', certPath,
  ], { stdio: 'ignore' })
  return { keyPath, certPath, key: readFileSync(keyPath), cert: readFileSync(certPath) }
}

function connectAndReadPeerCert(port, ca) {
  return new Promise((resolve, reject) => {
    const socket = tls.connect({
      host: '127.0.0.1',
      port,
      ca,
      rejectUnauthorized: false,
      servername: 'localhost',
    }, () => {
      const peer = socket.getPeerCertificate()
      socket.end()
      resolve({ subject: peer.subject, serialNumber: peer.serialNumber })
    })
    socket.on('error', reject)
  })
}

function captureStream() {
  const lines = []
  const stream = new Writable({
    write(chunk, _encoding, callback) {
      lines.push(chunk.toString('utf8'))
      callback()
    },
  })
  return {
    stream,
    events() {
      return lines
        .join('')
        .split('\n')
        .filter(Boolean)
        .map(line => JSON.parse(line))
    },
  }
}

test('live TLS reload swaps server certificate via setSecureContext and fails safe on invalid files', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'assistant-tls-reload-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))

  const activeCertFile = join(dir, 'server.pem')
  const activeKeyFile = join(dir, 'server.key')
  const first = makeCertPair(dir, 'first.assistant.local', 'first')
  const second = makeCertPair(dir, 'second.assistant.local', 'second')
  writeFileSync(activeCertFile, first.cert)
  writeFileSync(activeKeyFile, first.key)

  const server = createServer({ cert: first.cert, key: first.key, minVersion: 'TLSv1.2' }, (_req, res) => {
    res.writeHead(200, { 'Content-Type': 'text/plain' })
    res.end('ok')
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const port = server.address().port

  const stdout = captureStream()
  const stderr = captureStream()
  const watcher = watchTlsContext(server, {
    certFile: activeCertFile,
    keyFile: activeKeyFile,
    intervalMs: 0,
    stdout: stdout.stream,
    stderr: stderr.stream,
  })
  t.after(async () => {
    watcher.close()
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  })

  const initialPeer = await connectAndReadPeerCert(port, first.cert)
  assert.equal(initialPeer.subject.CN, 'first.assistant.local')

  // Half-written certificate must leave the current active TLS context intact.
  writeFileSync(activeCertFile, '-----BEGIN CERTIFICATE-----\ntruncated')
  assert.equal(watcher.reloadNow(), false)
  const afterCorruptPeer = await connectAndReadPeerCert(port, first.cert)
  assert.equal(afterCorruptPeer.serialNumber, initialPeer.serialNumber)
  assert.equal(stderr.events().some(e => e.event === 'tls_context_reload_failed'), true)

  // Mismatched key/cert pair must also fail safe without dropping the old cert.
  writeFileSync(activeCertFile, second.cert)
  writeFileSync(activeKeyFile, first.key)
  assert.equal(watcher.reloadNow(), false)
  const afterMismatchPeer = await connectAndReadPeerCert(port, first.cert)
  assert.equal(afterMismatchPeer.serialNumber, initialPeer.serialNumber)

  // Valid replacement pair swaps live without restarting the listener.
  writeFileSync(activeKeyFile, second.key)
  writeFileSync(activeCertFile, second.cert)
  assert.equal(watcher.reloadNow(), true)

  const reloadedPeer = await connectAndReadPeerCert(port, second.cert)
  assert.equal(reloadedPeer.subject.CN, 'second.assistant.local')
  assert.notEqual(reloadedPeer.serialNumber, initialPeer.serialNumber)
  const reloadEvents = stdout.events()
  assert.equal(reloadEvents.some(e => e.event === 'tls_context_reloaded'), true)
  assert.equal(JSON.stringify(reloadEvents).includes('PRIVATE KEY'), false)
})
