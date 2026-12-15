-- Used by both privileged migrations and lifecycle scripts. Never executed by HTTP.
SELECT set_config('platform.meta_role', :'meta_role', false);
SELECT set_config('platform.meta_password', :'meta_password', false);
DO $tenant_meta$
DECLARE
    tenant_role text := current_setting('platform.meta_role');
    parent_role text;
    obj record;
BEGIN
    IF tenant_role !~ '^tenant_meta_[0-9a-f]{32}$' THEN
        RAISE EXCEPTION 'invalid tenant SQL identity';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = tenant_role) THEN
        EXECUTE format('CREATE ROLE %I', tenant_role);
    END IF;
    EXECUTE format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION BYPASSRLS CONNECTION LIMIT 20 PASSWORD %L', tenant_role, current_setting('platform.meta_password'));
    -- NOINHERIT alone does not prevent SET ROLE: remove every membership.
    FOR parent_role IN
        SELECT parent.rolname FROM pg_auth_members m
        JOIN pg_roles parent ON parent.oid=m.roleid
        JOIN pg_roles member ON member.oid=m.member
        WHERE member.rolname=tenant_role
    LOOP
        EXECUTE format('REVOKE %I FROM %I', parent_role, tenant_role);
    END LOOP;
    EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', tenant_role, '30s');
    EXECUTE format('ALTER ROLE %I SET lock_timeout = %L', tenant_role, '10s');
    EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT, CREATE, TEMPORARY ON DATABASE %I TO %I', current_database(), tenant_role);
    -- Ownership is local to public; shared Auth/Storage roles are never granted.
    EXECUTE format('ALTER SCHEMA public OWNER TO %I', tenant_role);
    FOR obj IN
        SELECT c.relname, c.relkind FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
          AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=c.oid AND d.deptype='e' AND d.classid='pg_class'::regclass)
          AND NOT (c.relkind='S' AND EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.classid='pg_class'::regclass AND d.objid=c.oid
                AND d.refclassid='pg_class'::regclass AND d.deptype IN ('a','i')
          ))
        ORDER BY CASE WHEN c.relkind='S' THEN 1 ELSE 0 END, c.oid
    LOOP
        EXECUTE format('ALTER %s public.%I OWNER TO %I',
            CASE obj.relkind WHEN 'S' THEN 'SEQUENCE' WHEN 'v' THEN 'VIEW'
                WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END,
            obj.relname, tenant_role);
    END LOOP;
    FOR obj IN
        SELECT p.oid::regprocedure AS signature, p.prokind FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prokind IN ('f','p')
          AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=p.oid AND d.deptype='e' AND d.classid='pg_proc'::regclass)
    LOOP
        -- SECURITY DEFINER functions no longer carry a shared privileged owner.
        EXECUTE format('ALTER %s %s OWNER TO %I',
            CASE obj.prokind WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION' END,
            obj.signature, tenant_role);
    END LOOP;
    FOR obj IN
        SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
        WHERE n.nspname='public' AND t.typtype IN ('e','d')
          AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid=t.oid AND d.deptype='e' AND d.classid='pg_type'::regclass)
    LOOP
        EXECUTE format('ALTER %s public.%I OWNER TO %I',
            CASE WHEN (SELECT typtype FROM pg_type WHERE oid=format('public.%I',obj.typname)::regtype)='d' THEN 'DOMAIN' ELSE 'TYPE' END,
            obj.typname, tenant_role);
    END LOOP;
    -- Public SECURITY DEFINER triggers keep this identity after the ownership
    -- transfer. Realtime helpers are SECURITY INVOKER and need both schema
    -- USAGE and INSERT on messages. Realtime creates its tables lazily, using
    -- the same privileged login as this provisioner, so cover future tables too.
    CREATE SCHEMA IF NOT EXISTS realtime;
    EXECUTE format('GRANT USAGE ON SCHEMA realtime TO %I', tenant_role);
    IF to_regclass('realtime.messages') IS NOT NULL THEN
        EXECUTE format('GRANT INSERT ON realtime.messages TO %I', tenant_role);
    END IF;
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA realtime GRANT INSERT ON TABLES TO %I', current_user, tenant_role);
    -- Transfer supabase_realtime ownership so Studio (SQL Editor and Realtime UI)
    -- can manage public.* tables in the publication without superuser privileges.
    -- Keep supabase_realtime_messages_publication platform-owned (realtime.messages).
    -- PostgreSQL enforces table ownership on ADD TABLE and superuser on FOR ALL
    -- TABLES / FOR TABLES IN SCHEMA, so system schemas remain inaccessible.
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_publication p
        WHERE p.pubname = 'supabase_realtime'
          AND NOT p.puballtables
          AND NOT EXISTS (
              SELECT 1
              FROM pg_catalog.pg_publication_namespace pn
              WHERE pn.pnpubid = p.oid
          )
    ) THEN
        EXECUTE format('ALTER PUBLICATION supabase_realtime OWNER TO %I', tenant_role);
    END IF;
    FOR obj IN SELECT nspname FROM pg_namespace WHERE nspname IN ('auth','storage','extensions') LOOP
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', obj.nspname, tenant_role);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON ALL TABLES IN SCHEMA %I TO %I', obj.nspname, tenant_role);
        EXECUTE format('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA %I TO %I', obj.nspname, tenant_role);
    END LOOP;
    -- Auth/Storage migrations can create tables after initial provisioning on new projects.
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth')
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supabase_auth_admin') THEN
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE supabase_auth_admin IN SCHEMA auth GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON TABLES TO %I', tenant_role);
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE supabase_auth_admin IN SCHEMA auth GRANT USAGE, SELECT ON SEQUENCES TO %I', tenant_role);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
        DECLARE
            auth_service_role text := replace(tenant_role, 'tenant_meta_', 'tenant_auth_');
            stale_auth_role text;
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supabase_auth_admin') THEN
                FOR stale_auth_role IN
                    SELECT DISTINCT r.rolname
                    FROM pg_roles r
                    WHERE r.rolname ~ '^tenant_auth_[0-9a-f]{32}$'
                      AND (
                          EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'auth' AND c.relowner = r.oid)
                          OR EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'auth' AND p.proowner = r.oid)
                          OR EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace WHERE n.nspname = 'auth' AND t.typowner = r.oid)
                      )
                LOOP
                    EXECUTE format('REASSIGN OWNED BY %I TO supabase_auth_admin', stale_auth_role);
                END LOOP;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = auth_service_role) THEN
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA auth GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON TABLES TO %I', auth_service_role, tenant_role);
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA auth GRANT USAGE, SELECT ON SEQUENCES TO %I', auth_service_role, tenant_role);
            END IF;
        END;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'storage')
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supabase_storage_admin') THEN
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE supabase_storage_admin IN SCHEMA storage GRANT SELECT, INSERT, UPDATE, DELETE, REFERENCES ON TABLES TO %I', tenant_role);
        EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE supabase_storage_admin IN SCHEMA storage GRANT USAGE, SELECT ON SEQUENCES TO %I', tenant_role);
    END IF;
    -- Tenant-DB-scoped Vault privileges for S3 Vectors FDW secrets without
    -- granting superuser or shared role memberships.
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'vault') THEN
        EXECUTE format('GRANT USAGE ON SCHEMA vault TO %I', tenant_role);
        IF to_regclass('vault.secrets') IS NOT NULL THEN
            EXECUTE format('GRANT SELECT, DELETE ON vault.secrets TO %I', tenant_role);
        END IF;
        IF to_regclass('vault.decrypted_secrets') IS NOT NULL THEN
            EXECUTE format('GRANT SELECT ON vault.decrypted_secrets TO %I', tenant_role);
        END IF;
        FOR obj IN
            SELECT p.oid::regprocedure AS signature
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'vault'
              AND p.proname IN ('create_secret', 'update_secret', '_crypto_aead_det_decrypt')
        LOOP
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I', obj.signature, tenant_role);
        END LOOP;
    END IF;
END
$tenant_meta$;
DO $assistant_reader$
DECLARE
    reader_role text := replace(current_setting('platform.meta_role'), 'tenant_meta_', 'tenant_ai_reader_');
    reader_password text := encode(sha256(convert_to('assistant-reader-v1:' || current_setting('platform.meta_password'), 'UTF8')), 'hex');
    parent_role text;
BEGIN
    IF reader_role !~ '^tenant_ai_reader_[0-9a-f]{32}$' THEN
        RAISE EXCEPTION 'invalid assistant SQL identity';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=reader_role) THEN
        EXECUTE format('CREATE ROLE %I', reader_role);
    END IF;
    EXECUTE format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 4 PASSWORD %L', reader_role, reader_password);
    FOR parent_role IN
        SELECT parent.rolname FROM pg_auth_members m
        JOIN pg_roles parent ON parent.oid=m.roleid
        JOIN pg_roles member ON member.oid=m.member
        WHERE member.rolname=reader_role
    LOOP
        EXECUTE format('REVOKE %I FROM %I', parent_role, reader_role);
    END LOOP;
    EXECUTE format('ALTER ROLE %I SET default_transaction_read_only=on', reader_role);
    EXECUTE format('ALTER ROLE %I SET statement_timeout=%L', reader_role, '10s');
    EXECUTE format('ALTER ROLE %I SET lock_timeout=%L', reader_role, '2s');
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), reader_role);
    EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', reader_role);
    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I', reader_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT ON TABLES TO %I', current_setting('platform.meta_role'), reader_role);
END
$assistant_reader$;
SELECT set_config('platform.meta_password', '', false);
