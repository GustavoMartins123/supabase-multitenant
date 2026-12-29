"""Provisionamento das identidades de banco do control plane.

Este modulo executa DDL de role e por isso pertence ao comando privilegiado
`python -m app.schema_migrations`, nunca ao processo que atende requisicoes.
Ele evita dependencias do runtime da API para que o container de migracao
precise apenas do DSN administrativo e da senha do papel provisionado.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, quote

import asyncpg
from app.tenant_meta_identity import (
    tenant_meta_credentials,
    tenant_storage_policy_key,
    tenant_vector_fdw_key,
)


async def ensure_tenant_meta_roles(pool: asyncpg.Pool, *, admin_dsn: str, password: str) -> None:
    """Privileged migration of every existing tenant; missing DB/identity is an error."""
    from app import storage_policies

    template = Path(__file__).with_name("tenant_meta_role.sql").read_text(encoding="utf-8")
    storage_guard_sql = Path(__file__).with_name("studio_storage_policies.sql").read_text(encoding="utf-8")
    vector_fdw_guard_sql = Path(__file__).with_name("studio_vector_fdw_guard.sql").read_text(encoding="utf-8")
    storage_s3_region = storage_policies.resolve_storage_s3_region()
    # A tenant login must not inherit PostgreSQL's default PUBLIC CONNECT to
    # cluster databases (including template1). Service grants are explicit.
    async with pool.acquire() as conn:
        async with conn.transaction():
            databases = await conn.fetch("SELECT datname FROM pg_database WHERE datallowconn")
            roles = {r["rolname"] for r in await conn.fetch("SELECT rolname FROM pg_roles")}
            control_database = await conn.fetchval("SELECT current_database()")
            for database in databases:
                name = database["datname"]
                revoke = await conn.fetchval("SELECT format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', $1::text)", name)
                await conn.execute(revoke)
                if name == control_database:
                    for role in ("platform_app", "key_authorizer", "host_agent_rw", "platform_meta_admin", "platform_reader", "pgbouncer", "client_configuration_reader"):
                        if role in roles:
                            grant = await conn.fetchval("SELECT format('GRANT CONNECT ON DATABASE %I TO %I', $1::text, $2::text)", name, role)
                            await conn.execute(grant)
                if name == "meta_trap" and "meta_guest" in roles:
                    await conn.execute('GRANT CONNECT ON DATABASE meta_trap TO meta_guest')
    rows = await pool.fetch("SELECT name, tenant_uuid FROM projects ORDER BY name")
    dsn = urlsplit(admin_dsn)
    for row in rows:
        role, tenant_password = tenant_meta_credentials(row["tenant_uuid"], password)
        sql = template.replace(":'meta_role'", "'" + role + "'").replace(
            ":'meta_password'", "'" + tenant_password + "'"
        )
        tenant_dsn = urlunsplit(dsn._replace(path="/" + quote("_supabase_" + row["name"], safe="")))
        conn = await asyncpg.connect(tenant_dsn)
        try:
            async with conn.transaction():
                await conn.execute(sql)
                if await conn.fetchval(
                    "SELECT to_regclass('storage.objects') IS NOT NULL"
                    " OR to_regclass('realtime.messages') IS NOT NULL"
                    " OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner"
                    " WHERE c.oid = to_regclass('auth.users') AND r.rolname = 'supabase_auth_admin')"
                    " OR EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'wrappers')"
                ):
                    await conn.execute(
                        "SELECT set_config('platform.storage_policy_key',$1,true),"
                        "set_config('platform.vector_fdw_key',$2,true),"
                        "set_config('platform.vector_fdw_endpoint_url',$3,true),"
                        "set_config('platform.vector_fdw_aws_region',$4,true)",
                        tenant_storage_policy_key(row["tenant_uuid"], password).hex(),
                        tenant_vector_fdw_key(row["tenant_uuid"], password).hex(),
                        storage_policies.vector_fdw_endpoint_url(row["tenant_uuid"]),
                        storage_s3_region,
                    )
                    await conn.execute(storage_guard_sql + "\n" + vector_fdw_guard_sql)
        finally:
            await conn.close()


KEY_AUTHORIZER_ROLE = "key_authorizer"
KEY_AUTHORIZER_PASSWORD_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


async def ensure_client_configuration_reader_role(pool: asyncpg.Pool, *, password: str) -> None:
    if not KEY_AUTHORIZER_PASSWORD_RE.fullmatch(password):
        raise RuntimeError('CLIENT_CONFIGURATION_DB_PASSWORD must contain 32-128 URL-safe characters')
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute('''
                DO $$ BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='client_configuration_reader') THEN
                        CREATE ROLE client_configuration_reader;
                    END IF;
                END $$;
                ALTER ROLE client_configuration_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 12;
                ALTER ROLE client_configuration_reader SET search_path = public, pg_catalog;
                ALTER ROLE client_configuration_reader SET default_transaction_read_only = on;
                ALTER ROLE client_configuration_reader SET statement_timeout = '3s';
                ALTER ROLE client_configuration_reader SET lock_timeout = '1s';
                REVOKE ALL ON ALL TABLES IN SCHEMA public FROM client_configuration_reader;
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM client_configuration_reader;
                REVOKE CREATE ON SCHEMA public FROM client_configuration_reader;
                GRANT USAGE ON SCHEMA public TO client_configuration_reader;
                GRANT SELECT ON public_client_configurations TO client_configuration_reader;
            ''')
            statement = await conn.fetchval("SELECT format('ALTER ROLE client_configuration_reader PASSWORD %L',$1::text)", password)
            await conn.execute(statement)
            statement = await conn.fetchval("SELECT format('GRANT CONNECT ON DATABASE %I TO client_configuration_reader',current_database())")
            await conn.execute(statement)

HOST_AGENT_ROLE = "host_agent_rw"
HOST_AGENT_PASSWORD_RE = KEY_AUTHORIZER_PASSWORD_RE


async def ensure_key_authorizer_role(
    pool: asyncpg.Pool, *, password: str
) -> None:
    """Provision the fixed least-privilege data-plane database identity."""

    if not KEY_AUTHORIZER_PASSWORD_RE.fullmatch(password):
        raise RuntimeError(
            "KEY_AUTHORIZER_DB_PASSWORD must contain 32-128 URL-safe characters"
        )
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_roles WHERE rolname = 'key_authorizer'
                    ) THEN
                        CREATE ROLE key_authorizer WITH
                            LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
                            NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 40;
                    END IF;
                END
                $$;

                ALTER ROLE key_authorizer WITH
                    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
                    NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 40;
                ALTER ROLE key_authorizer SET search_path = public, pg_catalog;
                ALTER ROLE key_authorizer SET statement_timeout = '3s';
                ALTER ROLE key_authorizer SET lock_timeout = '1s';
                ALTER ROLE key_authorizer SET idle_in_transaction_session_timeout = '3s';

                REVOKE ALL ON ALL TABLES IN SCHEMA public FROM key_authorizer;
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM key_authorizer;
                REVOKE CREATE ON SCHEMA public FROM key_authorizer;
                GRANT USAGE ON SCHEMA public TO key_authorizer;

                GRANT SELECT (
                    id, name, api_gateway_token_hash, api_keyset_version,
                    opaque_keys_activated_at
                ) ON projects TO key_authorizer;
                GRANT SELECT (
                    id, project_id, kind, allowed_services, status
                ) ON project_api_key_slots TO key_authorizer;
                GRANT SELECT (
                    id, slot_id, secret_hash, status, activated_at,
                    activate_at, expires_at, last_used_at, confirmed_at
                ) ON project_api_keys TO key_authorizer;
                GRANT UPDATE (last_used_at)
                    ON project_api_keys TO key_authorizer;
                GRANT SELECT (project_id, secret_hash, is_active)
                    ON project_studio_keys TO key_authorizer;
                GRANT SELECT (project_id, enabled) ON project_edge_functions TO key_authorizer;
                GRANT SELECT (project_id, function_name, verify_jwt, published)
                    ON project_edge_function_configs TO key_authorizer;
                GRANT SELECT (id, project_id, kind, secret_hash, is_active)
                    ON project_function_keys TO key_authorizer;
                GRANT SELECT ON project_access_policies, slot_access_policies,
                    access_rate_epoch TO key_authorizer;
                GRANT EXECUTE ON FUNCTION initialize_access_rate_epoch(),
                    reconcile_access_rate_epoch(uuid),
                    consume_access_quota(uuid,uuid,boolean) TO key_authorizer;
                GRANT SELECT (public_ref) ON projects TO key_authorizer;
                GRANT SELECT (application_ref) ON project_api_key_slots TO key_authorizer;
                GRANT SELECT ON public_client_configurations TO key_authorizer;
                """
            )
            password_statement = await conn.fetchval(
                "SELECT format('ALTER ROLE key_authorizer PASSWORD %L', $1::text)",
                password,
            )
            await conn.execute(password_statement)
            grant_connect = await conn.fetchval(
                """
                SELECT format(
                    'GRANT CONNECT ON DATABASE %I TO key_authorizer',
                    current_database()
                )
                """
            )
            await conn.execute(grant_connect)


async def ensure_host_agent_rw_role(
    pool: asyncpg.Pool, *, password: str
) -> None:
    """Provision the least-privilege identity used by the host-agent.

    O agent precisa de lease/heartbeat/resultado nas tabelas host_agent_*,
    do inventario de containers e — para reautorizar cada comando por conta
    propria, sem confiar na Projects API — da leitura das colunas de
    identidade e associacao usadas pela matriz de autorizacao. Nenhum
    segredo de projeto, nenhuma escrita fora das tabelas do agent, nenhum
    database de tenant.
    """

    if not HOST_AGENT_PASSWORD_RE.fullmatch(password):
        raise RuntimeError(
            "HOST_AGENT_DB_PASSWORD must contain 32-128 URL-safe characters"
        )
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_roles WHERE rolname = 'host_agent_rw'
                    ) THEN
                        CREATE ROLE host_agent_rw WITH
                            LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
                            NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10;
                    END IF;
                END
                $$;

                ALTER ROLE host_agent_rw WITH
                    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
                    NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10;
                ALTER ROLE host_agent_rw SET search_path = public, pg_catalog;
                ALTER ROLE host_agent_rw SET statement_timeout = '5s';
                ALTER ROLE host_agent_rw SET lock_timeout = '2s';
                ALTER ROLE host_agent_rw SET idle_in_transaction_session_timeout = '15s';

                REVOKE ALL ON ALL TABLES IN SCHEMA public FROM host_agent_rw;
                REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM host_agent_rw;
                REVOKE CREATE ON SCHEMA public FROM host_agent_rw;
                GRANT USAGE ON SCHEMA public TO host_agent_rw;

                GRANT SELECT, INSERT, UPDATE ON host_agent_workers TO host_agent_rw;
                GRANT SELECT, INSERT, UPDATE ON host_agent_commands TO host_agent_rw;
                GRANT SELECT, INSERT, UPDATE, DELETE ON project_container_state
                    TO host_agent_rw;

                GRANT SELECT (
                    id, name, owner_id, tenant_uuid, public_ref,
                    automatic_key_rotation_enabled
                ) ON projects TO host_agent_rw;
                GRANT SELECT (id, is_active) ON users TO host_agent_rw;
                GRANT SELECT (user_id, group_name)
                    ON user_groups TO host_agent_rw;
                GRANT SELECT (project_id, user_id, role)
                    ON project_members TO host_agent_rw;
                """
            )
            password_statement = await conn.fetchval(
                "SELECT format('ALTER ROLE host_agent_rw PASSWORD %L', $1::text)",
                password,
            )
            await conn.execute(password_statement)
            grant_connect = await conn.fetchval(
                """
                SELECT format(
                    'GRANT CONNECT ON DATABASE %I TO host_agent_rw',
                    current_database()
                )
                """
            )
            await conn.execute(grant_connect)


async def ensure_platform_app_role(
    pool: asyncpg.Pool, *, password: str
) -> None:
    """Provision the Projects API application identity.

    DML completo apenas nas tabelas do schema public do control plane.
    Nenhum direito de administracao de cluster, nenhum database de tenant.
    """

    if not HOST_AGENT_PASSWORD_RE.fullmatch(password):
        raise RuntimeError(
            "PLATFORM_APP_DB_PASSWORD must contain 32-128 URL-safe characters"
        )
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_roles WHERE rolname = 'platform_app'
                    ) THEN
                        CREATE ROLE platform_app WITH
                            LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT
                            NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 100;
                    END IF;
                END
                $$;

                ALTER ROLE platform_app WITH
                    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT
                    NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 100;
                ALTER ROLE platform_app SET search_path = public, pg_catalog;
                ALTER ROLE platform_app SET idle_in_transaction_session_timeout = '60s';

                GRANT USAGE ON SCHEMA public TO platform_app;
                GRANT SELECT, INSERT, UPDATE, DELETE
                    ON ALL TABLES IN SCHEMA public TO platform_app;
                  GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public
                      TO platform_app;
                  REVOKE ALL ON access_rate_epoch FROM platform_app;
                  REVOKE INSERT, UPDATE, DELETE ON access_quota_usage FROM platform_app;
                """
            )
            password_statement = await conn.fetchval(
                "SELECT format('ALTER ROLE platform_app PASSWORD %L', $1::text)",
                password,
            )
            await conn.execute(password_statement)
            grant_connect = await conn.fetchval(
                """
                SELECT format(
                    'GRANT CONNECT ON DATABASE %I TO platform_app',
                    current_database()
                )
                """
            )
            await conn.execute(grant_connect)


async def ensure_platform_meta_admin_role(
    pool: asyncpg.Pool, *, password: str
) -> None:
    """Provision the dedicated identity used exclusively by Postgres-Meta.

    Membro de supabase_admin: credencial propria, revogavel e auditavel — o
    superuser em si nunca chega ao ambiente da Projects API. SUPERUSER e
    atributo e nao trafega por membership, entao leitura e DDL em auth e
    storage dependem das memberships e do BYPASSRLS abaixo.
    """

    if not HOST_AGENT_PASSWORD_RE.fullmatch(password):
        raise RuntimeError(
            "META_ADMIN_DB_PASSWORD must contain 32-128 URL-safe characters"
        )
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_roles
                        WHERE rolname = 'platform_meta_admin'
                    ) THEN
                        CREATE ROLE platform_meta_admin WITH
                            LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT
                            NOREPLICATION BYPASSRLS CONNECTION LIMIT 20;
                    END IF;
                END
                $$;

                ALTER ROLE platform_meta_admin WITH
                    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT
                    NOREPLICATION BYPASSRLS CONNECTION LIMIT 20;
                ALTER ROLE platform_meta_admin SET statement_timeout = '30s';
                ALTER ROLE platform_meta_admin SET lock_timeout = '10s';

                GRANT supabase_admin TO platform_meta_admin;

                DO $$
                BEGIN
                    IF EXISTS (
                        SELECT 1 FROM pg_roles WHERE rolname = 'dashboard_user'
                    ) THEN
                        GRANT dashboard_user TO platform_meta_admin;
                    END IF;
                END
                $$;

                GRANT pg_read_all_data TO platform_meta_admin;
                GRANT EXECUTE ON FUNCTION public.drop_project_replication_slot(text,text)
                  TO platform_meta_admin;
                GRANT EXECUTE ON FUNCTION public.drop_tenant_service_roles(uuid)
                  TO platform_meta_admin;

                DO $$
                DECLARE
                    service_admin text;
                BEGIN
                    FOREACH service_admin IN ARRAY ARRAY[
                        'supabase_auth_admin', 'supabase_storage_admin'
                    ] LOOP
                        IF EXISTS (
                            SELECT 1 FROM pg_roles WHERE rolname = service_admin
                        ) THEN
                            EXECUTE format(
                                'GRANT %I TO platform_meta_admin', service_admin
                            );
                        END IF;
                    END LOOP;
                END
                $$;
                """
            )
            password_statement = await conn.fetchval(
                "SELECT format('ALTER ROLE platform_meta_admin PASSWORD %L', $1::text)",
                password,
            )
            await conn.execute(password_statement)
            grant_connect = await conn.fetchval(
                """
                SELECT format(
                    'GRANT CONNECT ON DATABASE %I TO platform_meta_admin',
                    current_database()
                )
                """
            )
            await conn.execute(grant_connect)


async def ensure_mailer_template_role(pool, *, password):
    from app.mailer_db_role import role_sql
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(role_sql(password))


PLATFORM_READER_AUTH_USERS_COLUMNS: tuple[str, ...] = (
    "id",
    "email",
    "phone",
    "email_confirmed_at",
    "created_at",
    "last_sign_in_at",
    "raw_user_meta_data",
    "is_sso_user",
)
PLATFORM_READER_AUTH_SESSIONS_COLUMNS: tuple[str, ...] = (
    "id",
    "user_id",
    "created_at",
)


async def ensure_platform_reader_grants(
    pool: asyncpg.Pool, *, admin_dsn: str
) -> None:
    """Idempotently backfill strict column-level platform_reader grants on all tenant DBs."""
    role_exists = await pool.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'platform_reader')"
    )
    if not role_exists:
        return
    rows = await pool.fetch("SELECT name FROM projects ORDER BY name")
    if not rows:
        return
    users_cols = ", ".join(PLATFORM_READER_AUTH_USERS_COLUMNS)
    sessions_cols = ", ".join(PLATFORM_READER_AUTH_SESSIONS_COLUMNS)
    sql = f"""
    DO $platform_reader_grants$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
            REVOKE ALL ON SCHEMA auth FROM platform_reader;
            REVOKE ALL ON ALL TABLES IN SCHEMA auth FROM platform_reader;
            GRANT USAGE ON SCHEMA auth TO platform_reader;
            IF to_regclass('auth.users') IS NOT NULL THEN
                REVOKE ALL ON TABLE auth.users FROM platform_reader;
                GRANT SELECT ({users_cols}) ON auth.users TO platform_reader;
            END IF;
            IF to_regclass('auth.sessions') IS NOT NULL THEN
                REVOKE ALL ON TABLE auth.sessions FROM platform_reader;
                GRANT SELECT ({sessions_cols}) ON auth.sessions TO platform_reader;
            END IF;
        END IF;
        EXECUTE format('GRANT CONNECT ON DATABASE %I TO platform_reader', current_database());
    END
    $platform_reader_grants$;
    """
    dsn = urlsplit(admin_dsn)
    for row in rows:
        tenant_dsn = urlunsplit(
            dsn._replace(path="/" + quote("_supabase_" + row["name"], safe=""))
        )
        conn = await asyncpg.connect(tenant_dsn)
        try:
            async with conn.transaction():
                await conn.execute(sql)
        finally:
            await conn.close()
