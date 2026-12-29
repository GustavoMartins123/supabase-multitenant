import { pinNetworkHosts } from '../../servidor/volumes/functions/main/network-policy.ts'

const BEGIN = '# BEGIN SUPABASE_FUNCTIONS_DNS'
const END = '# END SUPABASE_FUNCTIONS_DNS'

function assert(condition: unknown, message = 'Assertion failed'): asserts condition {
  if (!condition) throw new Error(message)
}

function assertEquals<T>(actual: T, expected: T, message?: string): void {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(message ?? `Expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`)
  }
}

async function assertRejects(fn: () => Promise<unknown>, expectedSubstring: string): Promise<void> {
  try {
    await fn()
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error)
    assert(msg.includes(expectedSubstring), `Expected error containing "${expectedSubstring}", got "${msg}"`)
    return
  }
  throw new Error(`Expected rejection containing "${expectedSubstring}"`)
}

async function withTempHostsFixture(
  initialHosts: string,
  tenants: Record<string, unknown>,
  fn: (ctx: { hostsPath: string; tenantDir: string }) => Promise<void>,
) {
  const dir = await Deno.makeTempDir({ prefix: 'functions-network-' })
  const hostsPath = `${dir}/hosts`
  const tenantDir = `${dir}/tenant-config`
  await Deno.mkdir(tenantDir)
  await Deno.writeTextFile(hostsPath, initialHosts)
  for (const [name, payload] of Object.entries(tenants)) {
    const content = typeof payload === 'string' ? payload : JSON.stringify(payload)
    await Deno.writeTextFile(`${tenantDir}/${name}`, content)
  }
  try {
    await fn({ hostsPath, tenantDir })
  } finally {
    await Deno.remove(dir, { recursive: true })
  }
}

Deno.test('pinNetworkHosts rewrites in place, caches within TTL, rotates after expiry, and prunes removed hosts', async () => {
  await withTempHostsFixture(
    '127.0.0.1 localhost\n::1 localhost ip6-localhost\n10.0.0.5 supabase-db\n',
    {
      'alpha.json': { network_allowlist: ['api.stripe.com:443', 'api.stripe.com:8443'] },
      'beta.json': { network_allowlist: ['api.openai.com:443'] },
    },
    async ({ hostsPath, tenantDir }) => {
      const inodeBefore = (await Deno.stat(hostsPath)).ino
      let now = 1_700_000_000_000
      let stripeIps = ['1.1.1.1']
      const openaiIps = ['8.8.8.8']
      let calls = 0
      const resolveDns = (host: string, type: 'A' | 'AAAA') => {
        calls++
        if (type === 'AAAA') return Promise.resolve([])
        if (host === 'api.stripe.com') return Promise.resolve(stripeIps)
        if (host === 'api.openai.com') return Promise.resolve(openaiIps)
        return Promise.resolve([])
      }

      await pinNetworkHosts(['api.stripe.com:443', 'api.stripe.com:8443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
      })
      assertEquals(calls, 2)
      const firstText = await Deno.readTextFile(hostsPath)
      assert(firstText.includes('127.0.0.1 localhost'))
      assert(firstText.includes('10.0.0.5 supabase-db'))
      assert(firstText.includes(BEGIN) && firstText.includes(END))
      assert(firstText.includes('1.1.1.1 api.stripe.com'))
      assertEquals((await Deno.stat(hostsPath)).ino, inodeBefore)

      now += 30_000
      await pinNetworkHosts(['api.stripe.com:443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
      })
      assertEquals(calls, 2)

      await pinNetworkHosts(['api.openai.com:443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
      })
      const bothText = await Deno.readTextFile(hostsPath)
      assert(bothText.includes('1.1.1.1 api.stripe.com'))
      assert(bothText.includes('8.8.8.8 api.openai.com'))

      now += 40_000
      stripeIps = ['9.9.9.9']
      await pinNetworkHosts(['api.stripe.com:443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
      })
      const rotatedText = await Deno.readTextFile(hostsPath)
      assert(!rotatedText.includes('1.1.1.1 api.stripe.com'))
      assert(rotatedText.includes('9.9.9.9 api.stripe.com'))
      assert(rotatedText.includes('8.8.8.8 api.openai.com'))
      assertEquals((await Deno.stat(hostsPath)).ino, inodeBefore)

      await Deno.writeTextFile(`${tenantDir}/beta.json`, JSON.stringify({ network_allowlist: [] }))
      now += 61_000
      stripeIps = ['8.8.4.4']
      await pinNetworkHosts(['api.stripe.com:443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
      })
      const prunedText = await Deno.readTextFile(hostsPath)
      assert(!prunedText.includes('api.openai.com'))
      assert(!prunedText.includes('9.9.9.9 api.stripe.com'))
      assert(prunedText.includes('8.8.4.4 api.stripe.com'))
      assertEquals((await Deno.stat(hostsPath)).ino, inodeBefore)

      now += 61_000
      stripeIps = ['127.0.0.1']
      await assertRejects(
        () => pinNetworkHosts(['api.stripe.com:443'], {
          hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
        }),
        'Nonpublic',
      )
      assertEquals(await Deno.readTextFile(hostsPath), prunedText)

      stripeIps = []
      await assertRejects(
        () => pinNetworkHosts(['api.stripe.com:443'], {
          hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => now, resolveDns,
        }),
        'DNS is unavailable',
      )
      assertEquals(await Deno.readTextFile(hostsPath), prunedText)
    },
  )
})

Deno.test('pinNetworkHosts recovers from oversized legacy append-only hosts file and isolates bad tenant JSON', async () => {
  const bloated = '127.0.0.1 localhost\n::1 localhost ip6-localhost\n' +
    '1.1.1.1 api.legacy.example.com\n'.repeat(40_000) +
    '8.8.4.4 api.removed.example.com\n'
  assert(bloated.length > 1_048_576)
  await withTempHostsFixture(
    bloated,
    {
      'alpha.json': { network_allowlist: ['api.legacy.example.com:443'] },
      'broken.json': '{not-valid-json',
    },
    async ({ hostsPath, tenantDir }) => {
      const inodeBefore = (await Deno.stat(hostsPath)).ino
      const resolveDns = (_host: string, type: 'A' | 'AAAA') =>
        Promise.resolve(type === 'A' ? ['9.9.9.9'] : [])
      await pinNetworkHosts(['api.legacy.example.com:443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => 1_700_000_000_000, resolveDns,
      })
      const text = await Deno.readTextFile(hostsPath)
      assert(text.length < 4096)
      assert(!text.includes('1.1.1.1 api.legacy.example.com'))
      assert(text.includes('9.9.9.9 api.legacy.example.com'))
      assert(text.includes('8.8.4.4 api.removed.example.com'))
      assertEquals((await Deno.stat(hostsPath)).ino, inodeBefore)

      await Deno.remove(`${tenantDir}/broken.json`)
      await pinNetworkHosts(['api.legacy.example.com:443'], {
        hostsPath, tenantConfigDir: tenantDir, ttlMs: 60_000, nowMs: () => 1_700_000_070_000, resolveDns,
      })
      const cleaned = await Deno.readTextFile(hostsPath)
      assert(!cleaned.includes('api.removed.example.com'))
      assert(cleaned.includes('9.9.9.9 api.legacy.example.com'))
    },
  )
})

Deno.test('pinNetworkHosts rejects poisoned non-public legacy entry for an approved host', async () => {
  await withTempHostsFixture(
    '127.0.0.1 localhost\n127.0.0.1 api.stripe.com\n',
    { 'alpha.json': { network_allowlist: ['api.stripe.com:443'] } },
    async ({ hostsPath, tenantDir }) => {
      await assertRejects(
        () => pinNetworkHosts(['api.stripe.com:443'], {
          hostsPath,
          tenantConfigDir: tenantDir,
          resolveDns: () => Promise.resolve(['1.1.1.1']),
        }),
        'Nonpublic',
      )
    },
  )
})

const INDEX_TS_URL = new URL('../../servidor/volumes/functions/main/index.ts', import.meta.url).href

async function runSupervisorHarness(mode: 'legacy-ws' | 'wsfix-ws' | 'sse' | 'stream-cancel-error-abort' | 'late-create-timeout') {
  const harness = `
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const assert = (cond, msg) => { if (!cond) throw new Error(msg || 'assertion failed'); };
const project = 'test_alpha';
const ref = 'a'.repeat(20);
const uuid = '11111111-1111-4111-8111-111111111111';
const rev = '1'.repeat(64);
const projection = {
  project_ref: ref,
  technical_name: project,
  project_uuid: uuid,
  anon_key: 'synthetic-anon',
  service_role_key: 'synthetic-service',
  jwt_secret: 'synthetic-jwt-secret',
  network_allowlist: [],
};
const tenant = {
  project,
  uuid,
  jwt_secret: 'synthetic-jwt-secret',
  revision: rev,
  env: {
    SUPABASE_URL: 'http://supabase-nginx-test_alpha:8080',
    SUPABASE_PUBLIC_URL: 'http://127.0.0.1:8000',
    SUPABASE_ANON_KEY: 'synthetic-anon',
    SUPABASE_SERVICE_ROLE_KEY: 'synthetic-service',
    SUPABASE_DB_URL: 'postgresql://user:pass@db:5432/_supabase_test_alpha',
  },
  public_functions: ['ws', 'sse', 'ok', 'hang'],
  limits: { memory_limit_mb: 128, worker_timeout_ms: 1000, max_concurrent_project: 1 },
};
const files = new Map([
  ['/home/deno/tenant-config/test_alpha.json', JSON.stringify(projection)],
  ['/home/deno/runtime/tenants/test_alpha.json', JSON.stringify(tenant)],
  ['/home/deno/runtime/code/' + uuid + '/' + rev + '/ws/index.ts', 'export default {}'],
  ['/home/deno/runtime/code/' + uuid + '/' + rev + '/sse/index.ts', 'export default {}'],
  ['/home/deno/runtime/code/' + uuid + '/' + rev + '/ok/index.ts', 'export default {}'],
  ['/home/deno/runtime/code/' + uuid + '/' + rev + '/hang/index.ts', 'export default {}'],
]);
const fakeInfo = (size) => ({ isFile: true, isSymlink: false, ino: 1, size, mtime: new Date(1) });
const origLstat = Deno.lstat.bind(Deno);
const origStat = Deno.stat.bind(Deno);
const origReadTextFile = Deno.readTextFile.bind(Deno);
const origWriteTextFileSync = Deno.writeTextFileSync.bind(Deno);
Deno.lstat = async (path) => {
  const p = String(path);
  if (files.has(p)) return fakeInfo(files.get(p).length);
  if (p.startsWith('/home/deno/')) throw new Deno.errors.NotFound(p);
  return await origLstat(path);
};
Deno.stat = async (path) => {
  const p = String(path);
  if (files.has(p)) return fakeInfo(files.get(p).length);
  if (p.startsWith('/home/deno/')) throw new Deno.errors.NotFound(p);
  return await origStat(path);
};
Deno.readTextFile = async (path) => {
  const p = String(path);
  if (files.has(p)) return files.get(p);
  if (p.startsWith('/sys/fs/cgroup/')) throw new Deno.errors.NotFound(p);
  return await origReadTextFile(path);
};
Deno.writeTextFileSync = (path, data) => {
  if (String(path) === '/dev/shm/.edge-event-key') return;
  return origWriteTextFileSync(path, data);
};

let handler = null;
Deno.serve = (fn) => { handler = fn; return { finished: new Promise(() => {}), shutdown: async () => {} }; };

const alive = new Set();
const terminated = [];
let cleanupCalls = 0;
let seq = 0;
let sseController = null;
let sseCancelCount = 0;
let mode = ${JSON.stringify(mode)};
let createHook = null;
let fetchHook = null;

const userWorkersControl = {
  async create(options) {
    seq++;
    const key = 'worker-' + seq;
    if (createHook) {
      return await createHook(key, options);
    }
    alive.add(key);
    return {
      key,
      async fetch(req) {
        if (fetchHook) return await fetchHook(key, req);
        const pathname = new URL(req.url).pathname;
        if (pathname === '/ws') {
          return { status: 101, statusText: 'Switching Protocols', headers: new Headers(), body: null };
        }
        if (pathname === '/sse') {
          const stream = new ReadableStream({
            start(controller) {
              sseController = controller;
              controller.enqueue(new TextEncoder().encode('data: first\\n\\n'));
            },
            cancel() {
              sseCancelCount++;
            },
          });
          return new Response(stream, { status: 200, headers: { 'content-type': 'text/event-stream' } });
        }
        return Response.json({ key });
      },
    };
  },
  async tryCleanupIdleWorkers() {
    cleanupCalls++;
    return 0;
  },
  async memStats() {
    const stats = {};
    for (const key of alive) stats[key] = { used: 1 };
    return stats;
  },
};
if (mode === 'wsfix-ws' || mode === 'late-create-timeout') {
  userWorkersControl.terminate = async (key, force) => {
    terminated.push({ key, force });
    alive.delete(key);
    return true;
  };
}
globalThis.EdgeRuntime = { userWorkers: userWorkersControl };

await import(${JSON.stringify(INDEX_TS_URL)});
assert(typeof handler === 'function', 'Deno.serve handler was not registered');

const baseHeaders = () => ({ 'x-project-name': project, 'x-project-ref': ref });
const wsHeaders = () => ({
  ...baseHeaders(),
  upgrade: 'websocket',
  connection: 'Upgrade',
  'sec-websocket-version': '13',
  'sec-websocket-key': 'dGhlIHNhbXBsZSBub25jZQ==',
});

if (mode === 'legacy-ws' || mode === 'wsfix-ws') {
  const r1 = await handler(new Request('http://rt/ws', { headers: wsHeaders() }));
  assert(r1.status === 101, 'expected 101, got ' + r1.status);
  let secondDone = false;
  const r2Promise = handler(new Request('http://rt/ok', { headers: baseHeaders() })).then((res) => {
    secondDone = true;
    return res;
  });
  await sleep(6300);
  assert(!secondDone, 'WebSocket slot was released prematurely before isolate exit');
  if (mode === 'legacy-ws') {
    assert(cleanupCalls === 0, 'legacy runtime should pause tryCleanupIdleWorkers while WS is open, got ' + cleanupCalls);
  } else {
    assert(cleanupCalls > 0, 'wsfix runtime should continue running tryCleanupIdleWorkers while WS is open');
  }
  alive.delete('worker-1');
  const r2 = await r2Promise;
  assert(r2.status === 200, 'expected queued request to succeed after WS close, got ' + r2.status);
  alive.delete('worker-2');
  await sleep(250);
} else if (mode === 'sse') {
  const r1 = await handler(new Request('http://rt/sse', { headers: baseHeaders() }));
  assert(r1.status === 200, 'expected 200, got ' + r1.status);
  assert(r1.headers.get('x-accel-buffering') === 'no', 'missing x-accel-buffering: no');
  const reader = r1.body.getReader();
  const first = await reader.read();
  assert(!first.done && new TextDecoder().decode(first.value).includes('first'), 'missing first SSE chunk');
  let secondDone = false;
  const r2Promise = handler(new Request('http://rt/ok', { headers: baseHeaders() })).then((res) => {
    secondDone = true;
    return res;
  });
  await sleep(6300);
  assert(!secondDone, 'SSE stream slot was released prematurely while streaming');
  sseController.enqueue(new TextEncoder().encode('data: final\\n\\n'));
  sseController.close();
  const second = await reader.read();
  assert(!second.done && new TextDecoder().decode(second.value).includes('final'), 'missing final SSE chunk');
  const end = await reader.read();
  assert(end.done, 'stream should end');
  await sleep(200);
  assert(!secondDone, 'waitUntil/isolate exit slot was released before memStats dropped worker');
  alive.delete('worker-1');
  const r2 = await r2Promise;
  assert(r2.status === 200, 'expected queued request to succeed after SSE isolate exit');
  alive.delete('worker-2');
  await sleep(250);
} else if (mode === 'stream-cancel-error-abort') {
  const c1 = await handler(new Request('http://rt/sse', { headers: baseHeaders() }));
  await c1.body.cancel('client-stop');
  assert(sseCancelCount === 1, 'expected reader cancel propagation');
  alive.delete('worker-1');
  await sleep(200);

  fetchHook = async () => new Response(new ReadableStream({
    pull() { throw new Error('boom'); },
  }), { status: 200, headers: { 'content-type': 'text/event-stream' } });
  const c2 = await handler(new Request('http://rt/sse', { headers: baseHeaders() }));
  let sawError = false;
  try {
    await c2.body.getReader().read();
  } catch {
    sawError = true;
  }
  assert(sawError, 'expected stream error propagation');
  alive.delete('worker-2');
  await sleep(200);

  fetchHook = null;
  const ac = new AbortController();
  const c3 = await handler(new Request('http://rt/sse', { headers: baseHeaders(), signal: ac.signal }));
  ac.abort();
  await sleep(50);
  assert(sseCancelCount === 2, 'expected abort to cancel reader');
  await c3.body.cancel().catch(() => {});
  alive.delete('worker-3');
  await sleep(200);

  const ok = await handler(new Request('http://rt/ok', { headers: baseHeaders() }));
  assert(ok.status === 200, 'concurrency slot leaked after cancel/error/abort');
  alive.delete('worker-4');
  await sleep(250);
} else if (mode === 'late-create-timeout') {
  let resolveLate = null;
  createHook = (key) => {
    createHook = null;
    return new Promise((resolve) => {
      resolveLate = () => resolve({
        key,
        async fetch() { return Response.json({ late: true }); },
      });
    });
  };
  const r1Promise = handler(new Request('http://rt/hang', { headers: baseHeaders() }));
  await sleep(6200);
  const r2 = await handler(new Request('http://rt/ok', { headers: baseHeaders() }));
  assert(r2.status === 200, 'expected slot recovery after pre-response timeout');
  resolveLate();
  const r1 = await r1Promise;
  assert(r1.status === 500, 'expected 500 for timed-out late create, got ' + r1.status);
  assert(terminated.some((t) => t.key === 'worker-1' && t.force === true), 'expected orphan worker termination');
  const prevCleanups = cleanupCalls;
  alive.delete('worker-2');
  await sleep(250);
  assert(cleanupCalls > prevCleanups, 'expected sweep to stay unblocked after late create timeout');
}
console.log('HARNESS_OK:' + mode);
Deno.exit(0);
`
  const tempScript = await Deno.makeTempFile({ prefix: `functions-${mode}-`, suffix: '.mjs' })
  try {
    await Deno.writeTextFile(tempScript, harness)
    const cmd = new Deno.Command(Deno.execPath(), {
      args: ['run', '--allow-all', tempScript],
      stdout: 'piped',
      stderr: 'piped',
    })
    const output = await cmd.output()
    const stdout = new TextDecoder().decode(output.stdout)
    const stderr = new TextDecoder().decode(output.stderr)
    assert(output.success, `Harness ${mode} failed (exit ${output.code}):\nSTDOUT:\n${stdout}\nSTDERR:\n${stderr}`)
    assert(stdout.includes(`HARNESS_OK:${mode}`), `Missing success marker for ${mode}: ${stdout}`)
  } finally {
    await Deno.remove(tempScript)
  }
}

Deno.test('index.ts keeps WebSocket and SSE slots/isolates alive past worker_timeout_ms + 5s and releases cleanly', async () => {
  await Promise.all([
    runSupervisorHarness('legacy-ws'),
    runSupervisorHarness('wsfix-ws'),
    runSupervisorHarness('sse'),
    runSupervisorHarness('stream-cancel-error-abort'),
    runSupervisorHarness('late-create-timeout'),
  ])
})
