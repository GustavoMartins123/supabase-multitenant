"""Linux filesystem/lock contract; physical database lifecycle is not simulated here."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'servidor/generateProject/functions_config.py'
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location('functions_config_test', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@unittest.skipUnless(sys.platform == 'linux', 'Linux flock and fsync required; run the Docker harness')
class FunctionsProjectionLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.scripts = self.root / 'generateProject'
        (self.scripts / 'lib').mkdir(parents=True)
        (self.root / 'projects').mkdir()
        shutil.copy2(SCRIPT, self.scripts / SCRIPT.name)
        shutil.copy2(SCRIPT.with_name("functions_network.py"), self.scripts / "functions_network.py")
        shutil.copy2(ROOT / 'servidor/generateProject/lib/functions_config.sh', self.scripts / 'lib')
        self.seed('test_alpha')
        self.seed('test_beta')

    def seed(self, ref, generation='one', identity='11111111-1111-4111-8111-111111111111'):
        directory = self.root / 'projects' / ref
        directory.mkdir(exist_ok=True)
        (directory / '.env').write_text(f'PROJECT_ID={ref}\nPROJECT_UUID={identity}\nPROJECT_PUBLIC_REF={"a"*20 if ref == "test_alpha" else "b"*20}\n'
            f'ANON_KEY_PROJETO={ref}-anon-{generation}\nSERVICE_ROLE_KEY_PROJETO={ref}-service-{generation}\n'
            f'JWT_SECRET_PROJETO={ref}-jwt-{generation}\nPOSTGRES_PASSWORD=cluster-secret-never-project\n'
            'S3_PROTOCOL_ACCESS_KEY_SECRET=storage-secret-never-project\n', encoding='utf-8')

    def shell(self, script, check=True):
        prefix = f'SCRIPT_DIR="{self.scripts}"; PROJECT_ROOT="{self.root}"; source "$SCRIPT_DIR/lib/functions_config.sh"; '
        return subprocess.run(['bash', '-euc', prefix + script], capture_output=True, text=True, check=check)

    def read(self, ref):
        return json.loads((self.root / '.functions-tenants' / f'{ref}.json').read_text())

    def test_exact_projection_and_private_permissions(self):
        module.sync(self.root)
        data = self.read('test_alpha')
        self.assertEqual(set(data), {'project_ref', 'technical_name', 'project_uuid', 'anon_key', 'service_role_key', 'jwt_secret', 'network_allowlist'})
        self.assertNotIn('cluster-secret', json.dumps(data))
        self.assertNotIn('storage-secret', json.dumps(data))
        self.assertEqual((self.root / '.functions-tenants/test_alpha.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / '.functions-tenants').stat().st_mode & 0o777, 0o700)

    def test_project_compose_root_cannot_redirect_held_lifecycle_lock(self):
        self.shell('functions_config_lock test_alpha; PROJECT_ROOT=/nonexistent-compose-bind-root; '
                   'functions_config_withdraw test_alpha; functions_config_publish test_alpha')
        self.assertEqual(self.read('test_alpha')['technical_name'], 'test_alpha')
        for name in ('backup_project_impl.sh', 'restore_project_impl.sh'):
            script = (ROOT / 'servidor/generateProject/lib' / name).read_text(encoding='utf-8')
            loaded = script.index('source "$PROJECT_DIR/.env"')
            self.assertIn('PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"', script[loaded:script.index('for variable', loaded)])

    def test_create_duplicate_rotate_restore_rename_delete_projection_transitions(self):
        # These are the real shared projection primitives used by all six scripts.
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha; functions_config_publish test_alpha')
        self.assertEqual(self.read('test_alpha')['anon_key'], 'test_alpha-anon-one')
        self.shell('functions_config_lock test_alpha test_beta; functions_config_withdraw test_beta; functions_config_publish test_beta')
        self.assertEqual(self.read('test_beta')['technical_name'], 'test_beta')
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha')
        self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())
        self.seed('test_alpha', 'rotated')
        self.shell('functions_config_lock test_alpha; functions_config_publish test_alpha')
        self.assertEqual(self.read('test_alpha')['anon_key'], 'test_alpha-anon-rotated')
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha; functions_config_publish test_alpha')
        self.assertEqual(self.read('test_alpha')['anon_key'], 'test_alpha-anon-rotated')
        env = self.root / 'projects/test_alpha/.env'
        env.write_text(env.read_text().replace('PROJECT_PUBLIC_REF=' + 'a'*20, 'PROJECT_PUBLIC_REF=' + 'c'*20))
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha; functions_config_publish test_alpha')
        self.assertEqual(self.read('test_alpha')['project_ref'], 'c'*20)
        self.assertEqual(self.read('test_alpha')['technical_name'], 'test_alpha')
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha')
        shutil.rmtree(self.root / 'projects/test_alpha')
        module.sync(self.root)
        self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())

    def test_restart_isolates_unfinished_lifecycle_and_explicit_recovery_republishes(self):
        module.sync(self.root)
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha')
        self.assertTrue((self.root / '.functions-locks/test_alpha.withdrawn').is_file())
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), 'sync'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('functions_projection_isolated', result.stderr)
        self.assertIn('test_alpha', result.stderr)
        self.assertIn('unfinished_lifecycle', result.stderr)
        self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())
        self.assertTrue((self.root / '.functions-locks/test_alpha.withdrawn').is_file())
        self.assertEqual(self.read('test_beta')['anon_key'], 'test_beta-anon-one')
        # Caller has verified rollback; publish clears only this tenant's marker.
        self.shell('functions_config_lock test_alpha; functions_config_publish test_alpha')
        summary = module.sync(self.root)
        self.assertEqual(summary['isolated'], [])
        self.assertEqual(self.read('test_alpha')['anon_key'], 'test_alpha-anon-one')
        self.assertEqual(self.read('test_beta')['anon_key'], 'test_beta-anon-one')

    def test_clear_withdrawn_and_status_cli_enforce_state_validation(self):
        module.sync(self.root)
        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha')
        status_proc = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), 'status'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(status_proc.returncode, 1)
        status_payload = json.loads(status_proc.stdout)
        self.assertEqual(status_payload['healthy'], ['test_beta'])
        self.assertEqual(status_payload['isolated'][0]['project'], 'test_alpha')
        self.assertEqual(status_payload['isolated'][0]['reason'], 'unfinished_lifecycle')

        env = self.root / 'projects/test_alpha/.env'
        original_env = env.read_text(encoding='utf-8')
        env.write_text(original_env.replace('PROJECT_UUID=', 'OMITTED_UUID='), encoding='utf-8')
        refused = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), '--clear-withdrawn', 'test_alpha'],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertTrue((self.root / '.functions-locks/test_alpha.withdrawn').is_file())
        self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())

        env.write_text(original_env, encoding='utf-8')
        recovered = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), '--clear-withdrawn', 'test_alpha'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(json.loads(recovered.stdout), {'cleared': True, 'project': 'test_alpha', 'published': True})
        self.assertFalse((self.root / '.functions-locks/test_alpha.withdrawn').exists())
        self.assertEqual(self.read('test_alpha')['anon_key'], 'test_alpha-anon-one')
        healthy_status = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), 'status'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(healthy_status.returncode, 0, healthy_status.stderr)

        self.shell('functions_config_lock test_alpha; functions_config_withdraw test_alpha')
        shutil.rmtree(self.root / 'projects/test_alpha')
        cleaned = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), '--clear-withdrawn', 'test_alpha'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
        self.assertEqual(json.loads(cleaned.stdout), {'cleared': True, 'project': 'test_alpha', 'published': False})
        self.assertFalse((self.root / '.functions-locks/test_alpha.withdrawn').exists())
        self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())

    def test_invalid_duplicate_missing_identity_and_symlink_isolate_only_broken_tenant(self):
        module.sync(self.root)
        env = self.root / 'projects/test_alpha/.env'
        for corruption in ('PROJECT_ID=other_ref\n', 'JWT_SECRET_PROJETO=duplicate\n'):
            self.seed('test_alpha')
            env.write_text(env.read_text() + corruption)
            result = subprocess.run(
                [sys.executable, str(SCRIPT), '--root', str(self.root), 'sync'],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('invalid_project_state', result.stderr)
            self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())
            self.assertEqual(self.read('test_beta')['anon_key'], 'test_beta-anon-one')
        self.seed('test_alpha')
        source = env.read_text()
        env.write_text(source.replace('PROJECT_UUID=', 'OMITTED_UUID='))
        with self.assertRaises(ValueError):
            module.projection(self.root, 'test_alpha')
        env.unlink()
        env.symlink_to(self.root / 'projects/test_beta/.env')
        with self.assertRaises(OSError):
            module.projection(self.root, 'test_alpha')
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), 'sync'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / '.functions-tenants/test_alpha.json').exists())
        self.assertEqual(self.read('test_beta')['anon_key'], 'test_beta-anon-one')

    def test_noncanonical_entries_and_stale_files_do_not_wipe_healthy_tenants(self):
        module.sync(self.root)
        (self.root / 'projects/Bad-Name').mkdir()
        (self.root / '.functions-tenants/deleted_proj.json').write_text('{}', encoding='utf-8')
        (self.root / '.functions-tenants/.publish-leftover').write_text('tmp', encoding='utf-8')
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), 'sync'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('noncanonical_project_ref', result.stderr)
        self.assertEqual(sorted(p.name for p in (self.root / '.functions-tenants').iterdir()), ['test_alpha.json', 'test_beta.json'])

    def test_global_projection_corruption_fails_loud_without_wiping_healthy_files(self):
        module.sync(self.root)
        bad_dir = self.root / '.functions-tenants/unexpected_subdir'
        bad_dir.mkdir()
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.root), 'sync'],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unexpected directory', result.stderr)
        self.assertEqual(self.read('test_alpha')['anon_key'], 'test_alpha-anon-one')
        self.assertEqual(self.read('test_beta')['anon_key'], 'test_beta-anon-one')

    def test_direct_publish_without_lifecycle_locks_is_refused(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(self.root), 'publish', 'test_alpha'], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'lifecycle lock required', result.stderr)

    def test_tenant_lock_and_startup_sync_wait_for_lifecycle(self):
        signal_file = self.root / 'held'
        script = f'SCRIPT_DIR="{self.scripts}"; PROJECT_ROOT="{self.root}"; source "$SCRIPT_DIR/lib/functions_config.sh"; functions_config_lock test_alpha; touch "{signal_file}"; sleep 1.5'
        process = subprocess.Popen(['bash', '-euc', script])
        self.addCleanup(lambda: process.wait(timeout=5))
        deadline = time.monotonic() + 5
        while not signal_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(signal_file.exists())
        start = time.monotonic()
        module.sync(self.root)
        self.assertGreater(time.monotonic() - start, 0.5)


if __name__ == '__main__':
    unittest.main()
