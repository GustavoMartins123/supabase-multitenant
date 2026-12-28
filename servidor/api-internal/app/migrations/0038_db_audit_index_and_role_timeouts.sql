-- Index studio_audit_log by created_at for time-range queries and retention sweeps,
-- and apply role-tiered timeouts to public API roles without throttling admin roles.
CREATE INDEX IF NOT EXISTS idx_studio_audit_log_created_at
    ON studio_audit_log (created_at DESC);

DO $role_timeouts$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    ALTER ROLE anon SET statement_timeout = '8s';
    ALTER ROLE anon SET idle_in_transaction_session_timeout = '15s';
    ALTER ROLE anon SET lock_timeout = '5s';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    ALTER ROLE authenticated SET statement_timeout = '30s';
    ALTER ROLE authenticated SET idle_in_transaction_session_timeout = '30s';
    ALTER ROLE authenticated SET lock_timeout = '10s';
  END IF;
END
$role_timeouts$;
