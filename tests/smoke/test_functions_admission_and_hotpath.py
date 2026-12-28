from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
MAIN_DIR = ROOT / 'servidor/volumes/functions/main'


class FunctionsAdmissionAndHotPathTest(unittest.TestCase):
    def setUp(self) -> None:
        self.index_ts = (MAIN_DIR / 'index.ts').read_text(encoding='utf-8')
        self.cgroup_ts = (MAIN_DIR / 'cgroup-admission.ts').read_text(encoding='utf-8')
        self.network_ts = (MAIN_DIR / 'network-policy.ts').read_text(encoding='utf-8')

    def test_cgroup_admission_reads_real_cgroup_v2_and_degrades_cleanly(self) -> None:
        for file_name in (
            'memory.current',
            'memory.high',
            'memory.max',
            'memory.stat',
            'memory.pressure',
            'memory.events',
        ):
            with self.subTest(cgroup_file=file_name):
                self.assertIn(file_name, self.cgroup_ts)
        self.assertIn("'/sys/fs/cgroup'", self.cgroup_ts)
        self.assertIn("trimmed === 'max'", self.cgroup_ts)
        self.assertIn('inactive_file', self.cgroup_ts)
        self.assertIn('shmem', self.cgroup_ts)
        self.assertIn('Math.max(0, stat.inactiveFile - stat.shmem)', self.cgroup_ts)
        self.assertIn('avg10=', self.cgroup_ts)
        self.assertIn('parsed >= 0', self.cgroup_ts)
        self.assertIn('Math.max(this.lastHighEvents, snapshot.highEvents)', self.cgroup_ts)
        self.assertIn('throttleLatched', self.cgroup_ts)
        self.assertNotIn('someAvg10 >= 50', self.cgroup_ts)
        self.assertIn('derivedMaxGlobal', self.cgroup_ts)
        self.assertNotIn('Deno.env.get(', self.cgroup_ts)

    def test_index_sheds_with_503_retry_after_and_evicts_eszip_under_pressure(self) -> None:
        self.assertIn('cgroupAdmission.evaluate(limits.memory_limit_mb, totalRunning)', self.index_ts)
        self.assertIn('cgroupAdmission.evaluate(limits.memory_limit_mb, Math.max(0, totalRunning - 1))', self.index_ts)
        self.assertIn("status: 503, headers: { 'retry-after': '1' }", self.index_ts)
        self.assertIn("code: 'memory_pressure'", self.index_ts)
        self.assertIn('maybeReclaimEszipCache(limits.memory_limit_mb,', self.index_ts)
        self.assertIn('acquireSlot(project, limits.max_concurrent_project, effectiveMaxGlobal, request.signal)', self.index_ts)
        self.assertIn('Math.min(MAX_CONCURRENT_GLOBAL, globalCap)', self.index_ts)

    def test_hot_path_avoids_eszip_slice_copies_and_caches_cryptokeys(self) -> None:
        self.assertNotIn('hit.slice()', self.index_ts)
        self.assertNotIn('loaded.slice()', self.index_ts)
        self.assertIn('evictCachedEszip(eszipKey, maybeEszip)', self.index_ts)
        self.assertIn('existing.bytes !== expectedBytes', self.index_ts)
        self.assertIn('hit.bytes.byteLength === 0', self.index_ts)
        self.assertIn('getHmacKey(jwtVerifyKeys, project, jwtSecret', self.index_ts)
        self.assertIn('getHmacKey(hmacSignKeys, project, secret', self.index_ts)
        self.assertIn('evictTenantCaches(name)', self.index_ts)
        self.assertIn('lastRedactionRefs', self.index_ts)
        self.assertIn('inspectServiceArtifacts(servicePath)', self.index_ts)
        self.assertNotIn('if (allowlist.length > 0)', self.index_ts)
        self.assertIn('recheckedCanonical !== canonical', self.index_ts)
        self.assertIn('if (approved.length === 0) return', self.network_ts)

    def test_idle_sweep_runs_only_while_isolates_exist(self) -> None:
        self.assertIn('ensureSweepRunning()', self.index_ts)
        self.assertIn('stopSweepIfIdle()', self.index_ts)
        self.assertIn('clearInterval(sweepInterval)', self.index_ts)
        self.assertNotIn('\nsetInterval(() => {\n  void sweep()\n}, SWEEP_INTERVAL_MS)', self.index_ts)

    def test_security_and_isolation_invariants_preserved(self) -> None:
        for forbidden in ('Deno.env.get(', 'tenantCache', 'globalEnv', '/home/deno/projects', 'parseDotenv'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.index_ts)
                self.assertNotIn(forbidden, self.cgroup_ts)
        self.assertIn('forceCreate: true', self.index_ts)
        self.assertIn('const MAX_CONCURRENT_GLOBAL = 24', self.index_ts)
        self.assertIn('value.project_ref !== ref', self.index_ts)
        self.assertIn('canonical.edge_gateway_token', self.index_ts)
        self.assertIn('x-edge-gateway-token', self.index_ts)


if __name__ == '__main__':
    unittest.main()
