"""Smoke contracts and parser/guard tests for delegated realtime.messages RLS."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
API_ROOT = ROOT / "servidor/api-internal"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app import storage_policies as policies


class RealtimeMessagesRlsDelegationParserTests(unittest.TestCase):
    def test_allowed_realtime_messages_and_storage_enable_rls_statements_are_rewritten(self) -> None:
        script = """BEGIN;
        ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ONLY realtime.messages ENABLE ROW LEVEL SECURITY;
        ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
        ALTER TABLE storage.buckets ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS allow_read ON realtime.messages;
        CREATE POLICY allow_read ON realtime.messages FOR SELECT TO authenticated
            USING (realtime.topic() = 'room:' || (SELECT auth.uid())::text AND public.can_read_room(realtime.topic()));
        ALTER POLICY allow_read ON realtime.messages TO authenticated, service_role
            USING (realtime.topic() = 'room:' || auth.uid()::text AND auth.role() = 'authenticated');
        COMMIT;"""
        prepared = policies.prepare_policy_statements(script)
        self.assertIsNotNone(prepared)
        assert prepared is not None
        self.assertEqual(sum(delegated for _, delegated in prepared), 7)
        rewritten = policies.rewrite_policy_statements(
            prepared, uuid.uuid4(), key=b"k" * 32, now=1_700_000_000
        )
        self.assertTrue(rewritten.startswith("BEGIN;"))
        self.assertTrue(rewritten.endswith("COMMIT;"))
        self.assertEqual(rewritten.count("studio_storage_guard.execute_policy("), 7)

    def test_fail_closed_rejections_for_realtime_and_delegated_rls(self) -> None:
        rejected_queries = (
            "ALTER TABLE realtime.messages DISABLE ROW LEVEL SECURITY",
            "ALTER TABLE realtime.messages FORCE ROW LEVEL SECURITY",
            "ALTER TABLE realtime.messages NO FORCE ROW LEVEL SECURITY",
            "ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY, DISABLE ROW LEVEL SECURITY",
            "ALTER TABLE realtime.messages ADD COLUMN leaked text",
            "ALTER TABLE realtime.messages DROP COLUMN topic",
            "ALTER TABLE realtime.subscription ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE storage.objects DISABLE ROW LEVEL SECURITY",
            "ALTER TABLE storage.objects FORCE ROW LEVEL SECURITY",
            "ALTER TABLE storage.objects NO FORCE ROW LEVEL SECURITY",
            "ALTER TABLE auth.users ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE vault.secrets ENABLE ROW LEVEL SECURITY",
            "DROP TABLE realtime.messages",
            "DROP SCHEMA realtime",
            "TRUNCATE realtime.messages",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO PUBLIC USING (true)",
            "CREATE POLICY p ON realtime.messages FOR SELECT USING (true)",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO postgres USING (true)",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO supabase_realtime_admin USING (true)",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO authenticated USING (realtime.topic('x') = 'room:1')",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO authenticated USING (realtime.send('{}'::jsonb, 'ev', 't', true) IS NULL)",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO authenticated USING (EXISTS (SELECT 1 FROM realtime.subscription))",
            "CREATE POLICY p ON realtime.messages FOR SELECT TO authenticated USING (EXISTS (SELECT 1 FROM realtime.messages_2026_12_15))",
            "CREATE POLICY p ON realtime.subscription FOR SELECT TO authenticated USING (true)",
            "DROP POLICY p ON realtime.subscription",
            "DROP POLICY p ON realtime.messages CASCADE",
            "CREATE POLICY p ON auth.users FOR SELECT TO authenticated USING (true)",
            "CREATE POLICY p ON vault.secrets FOR SELECT TO authenticated USING (true)",
            "CREATE TRIGGER t AFTER INSERT ON realtime.messages FOR EACH ROW EXECUTE FUNCTION public.fn()",
            "DROP TRIGGER t ON realtime.messages",
            "CREATE INDEX idx_rt ON realtime.messages (topic)",
            "DROP INDEX realtime.idx_rt",
            "ALTER TABLE public.items OWNER TO supabase_realtime_admin",
            "SET ROLE supabase_realtime_admin",
            "SET ROLE supabase_realtime_admin; ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY; RESET ROLE",
            "SET ROLE supabase_realtime_admin; CREATE POLICY p ON realtime.messages FOR SELECT TO authenticated USING (realtime.topic() = 'room:1'); RESET ROLE",
            "DO $$ BEGIN SET ROLE supabase_realtime_admin; END $$",
        )
        for sql in rejected_queries:
            with self.subTest(sql=sql), self.assertRaises(policies.StoragePolicyError):
                policies.prepare_policy_statements(sql)


class RealtimeMessagesRlsSqlAndProvisioningContractsTests(unittest.TestCase):
    def test_sql_guard_enforces_non_superuser_realtime_owner_and_strict_rls_scope(self) -> None:
        sql = (API_ROOT / "app/studio_storage_policies.sql").read_text(encoding="utf-8")
        self.assertIn(
            "CREATE ROLE supabase_realtime_admin WITH NOINHERIT NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;",
            sql,
        )
        self.assertIn("GRANT supabase_realtime_admin TO %I WITH INHERIT TRUE, SET FALSE", sql)
        self.assertIn("WHERE nspname IN ('public','auth','storage','realtime','extensions')", sql)
        self.assertIn("EXECUTE 'ALTER TABLE realtime.messages OWNER TO supabase_realtime_admin';", sql)
        self.assertIn("ENABLE\\s+ROW\\s+LEVEL\\s+SECURITY\\s*$", sql)
        self.assertIn("OR (n.nspname='realtime' AND c.relname='messages')", sql)
        self.assertIn("OR (cn.nspname='realtime' AND c.relname='messages')", sql)
        self.assertIn("AND pol.polname=obj_name::name", sql)
        self.assertIn("WHERE member.rolname='supabase_realtime_admin'", sql)
        self.assertIn("granted.rolname IN ('anon','authenticated','service_role')", sql)
        self.assertIn("AND NOT m.inherit_option", sql)
        self.assertIn("rolsuper OR rolinherit OR rolcanlogin", sql)
        self.assertIn("EXCEPTION WHEN duplicate_object OR unique_violation THEN", sql)
        self.assertNotIn("GRANT supabase_admin TO", sql)
        self.assertNotIn("GRANT postgres TO", sql)

    def test_provisioning_and_lifecycle_scripts_wire_realtime_messages_delegation(self) -> None:
        cp_roles = (API_ROOT / "app/control_plane_roles.py").read_text(encoding="utf-8")
        meta_sh = (ROOT / "servidor/generateProject/lib/tenant_meta_role.sh").read_text(encoding="utf-8")
        duplicate_sh = (ROOT / "servidor/generateProject/lib/duplicate_project_impl.sh").read_text(encoding="utf-8")
        restore_sh = (ROOT / "servidor/generateProject/lib/restore_project_impl.sh").read_text(encoding="utf-8")

        self.assertIn("to_regclass('realtime.messages') IS NOT NULL", cp_roles)
        self.assertIn("to_regclass('realtime.messages') IS NOT NULL", meta_sh)
        self.assertIn("CREATE ROLE supabase_realtime_admin WITH NOINHERIT NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;", duplicate_sh)
        self.assertIn("CREATE ROLE supabase_realtime_admin WITH NOINHERIT NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;", restore_sh)


if __name__ == "__main__":
    unittest.main()
