import { readFileSync, mkdirSync } from 'node:fs'
import { createServer } from 'node:https'
import { AssistantStore } from './store.mjs'
import { createHandler } from './app.mjs'
import { gateway } from './gateway.mjs'
import { watchTlsContext } from './tls.mjs'

const readSecret = name => {
  const value = readFileSync(`/run/secrets/${name}`, 'utf8').trim()
  if (!/^[0-9a-f]{64}$/.test(value)) throw new Error(`Invalid assistant secret: ${name}`)
  return value
}
process.umask(0o077)
mkdirSync('/data', { recursive: true, mode: 0o700 })
const masterKey = readSecret('ASSISTANT_MASTER_KEY')
const secret = readSecret('ASSISTANT_GATEWAY_KEY')
const executionSecret = readSecret('ASSISTANT_EXECUTION_HMAC_SECRET')
if (executionSecret === secret || executionSecret === masterKey || secret === masterKey) {
  throw new Error('Assistant secrets must be distinct')
}
const tlsCertFile = process.env.TLS_CERT_FILE || '/tls/server.pem'
const tlsKeyFile = process.env.TLS_KEY_FILE || '/run/secrets/ASSISTANT_TLS_KEY'
const tlsCaFile = process.env.TLS_CA_FILE || '/tls/ca.pem'
const store = new AssistantStore('/data/assistant.sqlite3', masterKey)
const ca = readFileSync(tlsCaFile)
const handler = createHandler({ store, secret, call: gateway(secret, ca, executionSecret) })
const server = createServer({ cert: readFileSync(tlsCertFile), key: readFileSync(tlsKeyFile), minVersion: 'TLSv1.2' }, handler)
server.requestTimeout = 125_000
server.headersTimeout = 15_000
const tlsWatcher = watchTlsContext(server, { certFile: tlsCertFile, keyFile: tlsKeyFile, minVersion: 'TLSv1.2' })
server.listen(3443, '0.0.0.0', () => process.stdout.write('Studio assistant ready (TLS)\n'))
for (const signal of ['SIGTERM', 'SIGINT']) {
  process.on(signal, () => {
    tlsWatcher.close()
    server.close(() => { store.close(); process.exit(0) })
  })
}
