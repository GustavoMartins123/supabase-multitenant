# Tenant SQL, DDL, and RLS Contract

This document is the canonical specification for PostgreSQL identities, per-schema privileges, delegated DDL/RLS boundaries, and SQL execution rules inside per-project databases (`_supabase_<project_ref>`) in `supabase-multitenant`.

Read this alongside [Tenant SQL administration](tenant-sql-administration.md) (credential derivation and isolation tests), [Multi-tenant Realtime authentication](../09-multi-tenant-realtime-authentication.md), and [Shared Storage, S3, and Storage Vectors](storage-vectors-lifecycle.md).

---

## 1. Per-Tenant PostgreSQL Role Model

Every project database is isolated using per-tenant PostgreSQL roles keyed on the immutable lowercase 32-hex `tenant_uuid` (`<uuid32>`, i.e., `tenant_uuid` without hyphens), so roles survive project renames.

### Role matrix

| Role | Scope | Login & Attributes | Role Memberships | Session Limits / Config | Purpose & Privileges |
| --- | --- | --- | --- | --- | --- |
| `tenant_meta_<uuid32>` | Per-tenant | `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOINHERIT`, `NOREPLICATION`, `BYPASSRLS` | **Zero** (every membership in `pg_auth_members` is explicitly revoked) | `CONNECTION LIMIT 20`, `statement_timeout = '30s'`, `lock_timeout = '10s'` | Studio SQL Editor and Postgres-Meta session identity. `CONNECT, CREATE, TEMPORARY` on its own tenant database only. Owns `public`, non-extension `public` objects, user-created schemas, and `PUBLICATION supabase_realtime`. Holds tenant-local DML on `auth`/`storage`/`extensions`, `USAGE` + `INSERT` on `realtime.messages`, scoped `vault` access, and `EXECUTE` on HMAC-gated guard functions. |
| `tenant_ai_reader_<uuid32>` | Per-tenant | `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOINHERIT`, `NOREPLICATION`, `NOBYPASSRLS` | **Zero** (all memberships revoked) | `CONNECTION LIMIT 4`, `default_transaction_read_only = on`, `statement_timeout = '10s'`, `lock_timeout = '2s'` | Read-only Studio AI Assistant inspection role. `CONNECT` on its own tenant database, `USAGE` on `public`, and `SELECT` on `public` tables (plus default `SELECT` privileges on tables created by `tenant_meta_<uuid32>`). |
| `tenant_auth_<uuid32>` | Per-tenant | `LOGIN`, `INHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | `supabase_auth_admin` **only** (`CREATEROLE` is never inherited in PostgreSQL) | `search_path = auth`, `idle_in_transaction_session_timeout = 60000` (60s), `log_statement = 'none'` | Dedicated GoTrue (Auth) service role for the project. `CONNECT, TEMPORARY, CREATE` on its own tenant database only. |
| `tenant_rest_<uuid32>` | Per-tenant | `LOGIN`, `NOINHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | `anon`, `authenticated`, `service_role` **only** (never `authenticator`) | `statement_timeout = '8s'`, `lock_timeout = '8s'`, inherits `session_preload_libraries` from `authenticator` | Dedicated PostgREST service role for the project. `CONNECT, TEMPORARY` on its own tenant database only; switches via `SET ROLE` into `anon`, `authenticated`, or `service_role` per request. |
| `platform_reader` | Shared telemetry reader | `LOGIN`, unprivileged (`NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS`) | None required | `CONNECTION LIMIT 20`, `statement_timeout = '5s'`, `idle_in_transaction_session_timeout = '15s'` | Narrow control-plane telemetry reader. `CONNECT` on tenant databases, `USAGE` on `auth`, and column-level `SELECT` **only** on `auth.users(id, email, phone, email_confirmed_at, created_at, last_sign_in_at, raw_user_meta_data, is_sso_user)` and `auth.sessions(id, user_id, created_at)`. No access to password hashes, tokens, or `public` tables. |
| `tenant_storage_policy_<uuid32>` | Per-tenant internal delegation owner | `NOLOGIN`, `INHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin` **only** (never `supabase_admin` or `postgres`) | N/A (`NOLOGIN`) | Owns the `SECURITY DEFINER` function `studio_storage_guard.execute_policy(text, bigint, text)` inside the tenant database. Executes only HMAC-signed, AST-validated delegated DDL without ever granting memberships to `tenant_meta_<uuid32>`. |
| `supabase_realtime_admin` | Shared least-privilege Realtime table owner | `NOLOGIN`, `NOINHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | **Zero** (provisioning fails closed if any privileged attribute or role membership is present) | N/A (`NOLOGIN`) | Canonical non-superuser owner of `realtime.messages`. Granted `USAGE` on `realtime` and granted to `tenant_storage_policy_<uuid32>` so delegated RLS on `realtime.messages` works without superuser delegation. |

### Isolation guarantees

- **Zero superuser and zero role memberships on `tenant_meta_<uuid32>` and `tenant_ai_reader_<uuid32>`:** Because `NOINHERIT` alone does not prevent `SET ROLE`, provisioning explicitly revokes every row in `pg_auth_members` for both roles. `tenant_meta_<uuid32>` cannot escalate to `postgres`, `supabase_admin`, `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin`, `supabase_functions_admin`, `service_role`, or any other role.
- **`BYPASSRLS` is strictly tenant-local:** `tenant_meta_<uuid32>` has `BYPASSRLS` solely to support administrative DML inside its own database. It does not grant access to any other database, system table ownership, or cluster-wide DDL.
- **Database-level connection lock:** `CONNECT` and `TEMPORARY` are revoked from `PUBLIC` on every cluster database (`postgres`, `_supabase`, `_supabase_template`, `template0`, `template1`, `meta_trap`, and every `_supabase_<project_ref>`). Shared `authenticator` and `supabase_auth_admin` also have `CONNECT`, `TEMPORARY`, and `CREATE` revoked on tenant databases once `tenant_rest_<uuid32>` and `tenant_auth_<uuid32>` are provisioned.
- **Stale `tenant_auth_*` ownership cleanup:** During provisioning, duplication, and restore, objects owned by `tenant_auth_<uuid32>` inside `auth` are reassigned to `supabase_auth_admin` so schema ownership remains consistent across lifecycle operations.
- **Server-only and fallback roles:** `platform_meta_admin` is a server-only identity used strictly for bounded lifecycle operations (never for browser-supplied SQL). `meta_guest` is an ultra-restricted fallback role locked to the empty `meta_trap` database; see [Postgres-Meta hardening](../10-postgres-meta-hardening.md).

---

## 2. Golden Rule: Delegated DDL Must Be Top-Level

> **CRITICAL RULE:** Every delegated DDL statement targeting `storage.objects`, `storage.buckets`, `auth.users`, `auth.identities`, `realtime.messages`, or S3 Vectors FDW (`CREATE/DROP FOREIGN DATA WRAPPER`, `ALTER SERVER`) **MUST be written as a top-level SQL statement — NEVER inside `DO $$ ... EXECUTE ... $$` or a PL/pgSQL function.**

### How delegated SQL execution works

When Studio executes SQL via `POST /api/projects/{ref}/meta/query`, the Projects API intercepts the request before forwarding it to `postgres-meta`:

1. `storage_policies.prepare_policy_statements()` parses the SQL string with `pglast` into top-level PostgreSQL AST statements.
2. Forbidden statements (role/password mutations, `SET SESSION AUTHORIZATION`, ownership transfers to protected roles, internal guard schema/event-trigger manipulation, disallowed `DROP`/`TRUNCATE` in `realtime`, invalid `SET ROLE`, etc.) are rejected immediately with **HTTP `400`** (`StoragePolicyError`).
3. Allowed **top-level** delegated DDL statements are validated against strict AST rules and rewritten by `rewrite_policy_statements()` into short-lived HMAC-SHA256-signed calls (60-second TTL, accepted up to +65s in SQL, bound to `session_user = tenant_meta_<uuid32>`):
   - Storage / Auth / Realtime DDL -> `SELECT studio_storage_guard.execute_policy(<hex-decoded SQL>, <expires>, <hmac_proof>);`
   - S3 Vectors FDW wrapper create/drop -> `SELECT studio_vector_fdw_guard.{ensure|drop}_s3_vectors_fdw(<fdw_name>, <expires>, <hmac_proof>);`
4. The rewritten SQL runs inside the caller's normal transaction as `tenant_meta_<uuid32>`. Only the signed guard call temporarily executes with the owner's narrow privileges (`tenant_storage_policy_<uuid32>` for Storage/Auth/Realtime; superuser-owned `studio_vector_fdw_guard` strictly for `s3_vectors_fdw` wrapper registration).

### Why `DO $$ ... EXECUTE ... $$` fails with `42501`

Inside a `DO $$ ... $$` block, dynamic SQL passed to `EXECUTE '...'` is an opaque string inside a `DoStmt` node — **not** a top-level DDL node in the PostgreSQL parser AST.

As a result:

1. The Projects API AST rewriter does **not** detect or rewrite the inner DDL statement into `studio_storage_guard.execute_policy(...)`.
2. The `DO` block passes straight through to PostgreSQL and executes directly as `tenant_meta_<uuid32>`.
3. Because `tenant_meta_<uuid32>` does not own `realtime.messages`, `storage.objects`, `storage.buckets`, `auth.users`, or `auth.identities`, PostgreSQL aborts with:

```text
ERROR:  42501: must be owner of table messages
CONTEXT:  SQL statement "ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY"
PL/pgSQL function inline_code_block line 5 at EXECUTE
```

Use native top-level idempotent PostgreSQL statements instead of `DO $$ IF NOT EXISTS ... EXECUTE`:

- `ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY;` (already idempotent in PostgreSQL)
- `DROP POLICY IF EXISTS "..." ON realtime.messages;` followed by `CREATE POLICY "..." ON realtime.messages ...;`
- `DROP TRIGGER IF EXISTS ... ON auth.users;` followed by `CREATE TRIGGER ...;` (or `CREATE OR REPLACE TRIGGER ...;`)
- `CREATE INDEX IF NOT EXISTS ... ON storage.objects (...);`
- `DROP INDEX IF EXISTS storage.<managed_index>;`

*(The sole narrow `DO $$` exception supported by the rewriter is the Studio UI's S3 Vectors `CREATE SERVER` template using a single `execute format(...)` call with literal/variable arguments, which rewrites and pins `endpoint_url` and `aws_region` and is independently enforced by the `studio_vector_fdw_enforce_server_endpoint` event trigger.)*

### `SET ROLE` wrapper rules

- **Allowed compatibility wrappers (top-level only):** `SET [LOCAL] ROLE supabase_storage_admin; ... RESET ROLE;` and `SET [LOCAL] ROLE supabase_auth_admin; ... RESET ROLE;` are accepted **only** at top level wrapping one or more allowed delegated DDL statements for that exact matching schema (`storage` or `auth`). The Projects API strips the `SET ROLE` / `RESET ROLE` wrapper and rewrites the inner DDL into signed `execute_policy(...)` calls. Empty blocks, mismatched schemas, or non-delegated statements before `RESET ROLE` (or transaction boundary) fail with HTTP `400`.
- **Forbidden:**
  - `SET ROLE supabase_realtime_admin` is **never permitted** (neither at top level nor inside `DO $$`). Write `realtime.messages` DDL directly at top level without any `SET ROLE`.
  - Delegated `realtime.messages` DDL cannot run inside an active `SET ROLE supabase_storage_admin` or `SET ROLE supabase_auth_admin` block — close it with `RESET ROLE` first.
  - Any `SET ROLE` inside `DO $$` blocks is rejected with HTTP `400`.
  - `SET SESSION AUTHORIZATION`, `CREATE/ALTER/DROP ROLE`, and role `GRANT`/`REVOKE` are rejected both at top level and inside `DO $$` / function bodies.

---

## 3. Complete Per-Schema SQL and DDL Matrix

### Quick overview

| Schema / Target | Direct Owner | DML as `tenant_meta_*` | Allowed DDL via Studio SQL | Forbidden / Restricted |
| --- | --- | --- | --- | --- |
| `public` & user-created schemas | `tenant_meta_<uuid32>` (excluding extension objects) | Full | Full DDL (tables, views, indexes, triggers, functions, RLS, types, new user schemas) | Changing owner to protected/internal roles; mutating extension-owned objects |
| `storage.objects`, `storage.buckets` | `supabase_storage_admin` | `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `REFERENCES` + sequence `USAGE, SELECT` | Top-level delegated: `ENABLE ROW LEVEL SECURITY`, `CREATE/ALTER/DROP POLICY`, triggers, indexes, `DROP INDEX` (managed only) | `DISABLE`/`FORCE`/`NO FORCE` RLS, `CONCURRENTLY`, custom `TABLESPACE`, `CONSTRAINT TRIGGER`, bulk `ENABLE/DISABLE TRIGGER ALL/USER`, table schema DDL, other `storage.*` tables |
| `auth.users`, `auth.identities` | `supabase_auth_admin` | `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `REFERENCES` + sequence `USAGE, SELECT` | Top-level delegated: triggers and indexes only (`DROP INDEX` for managed only) | **No RLS policies or RLS toggles**, no delegated DDL on other `auth.*` tables (`auth.sessions`, etc.), no `SECURITY INVOKER` trigger functions, no `CONCURRENTLY`, no table schema DDL |
| `realtime` (`PUBLICATION supabase_realtime` & `realtime.messages`) | Publication: `tenant_meta_<uuid32>`; `realtime.messages`: `supabase_realtime_admin` | `USAGE` on `realtime`; `INSERT` on `realtime.messages` (+ default `INSERT` for future tables) | `ALTER PUBLICATION supabase_realtime` for owned tables; top-level delegated `ENABLE ROW LEVEL SECURITY` and `CREATE/ALTER/DROP POLICY` on `realtime.messages` | `FOR ALL TABLES` / `FOR TABLES IN SCHEMA` on publication; altering `supabase_realtime_messages_publication`; `DISABLE`/`FORCE`/`NO FORCE` RLS; triggers/indexes on `realtime.*`; `realtime.subscription` or partition tables; `DROP`/`TRUNCATE` in `realtime`; `SET ROLE supabase_realtime_admin` |
| `vault` | Platform / extension owner | `USAGE`; `SELECT, DELETE` on `vault.secrets`; `SELECT` on `vault.decrypted_secrets`; `EXECUTE` on `create_secret`, `update_secret`, `_crypto_aead_det_decrypt` | Delegated S3 Vectors FDW setup (`wrappers` check, `CREATE/DROP FOREIGN DATA WRAPPER` for `s3_vectors_fdw`, pinned `CREATE/ALTER SERVER`, `IMPORT FOREIGN SCHEMA`) | Any RLS/policy DDL on `vault.*`, `ALTER FOREIGN DATA WRAPPER`, non-`s3_vectors_fdw` wrappers, unpinned `endpoint_url`/`aws_region` |
| `extensions` | Platform / extension owner | `USAGE`; table DML + sequence `USAGE, SELECT` | `CREATE EXTENSION [IF NOT EXISTS] wrappers [WITH SCHEMA extensions]` (rewritten to pre-installed check) | Reserved schema (no user DDL); installing arbitrary or privileged extensions |
| `net` (`pg_net`), `supabase_functions` | `supabase_admin` / `supabase_functions_admin` | None directly as `tenant_meta_<uuid32>` (granted only to `supabase_functions_admin`, `postgres`, `service_role`) | None (reserved schemas) | Direct execution by `tenant_meta_*`, `anon`, `authenticated`, or `PUBLIC`; any DDL |
| `studio_storage_guard`, `studio_trigger_guard`, `studio_vector_fdw_guard`, `meta_guard` | Superuser / `tenant_storage_policy_<uuid32>` (`execute_policy` only) | None (tables explicitly revoked from `tenant_meta_*`) | Strictly forbidden | Any direct query, function call, DDL, `GRANT`, `RENAME`, or `ALTER/DROP EVENT TRIGGER` |

---

### 3.1 `public` and user-created schemas

- **User schema definition:** Any non-empty schema name that does not start with `pg_` and is not in `RESERVED_SCHEMAS` (`pg_catalog`, `pg_toast`, `information_schema`, `storage`, `auth`, `realtime`, `_realtime`, `_analytics`, `net`, `supabase_functions`, `vault`, `pgsodium`, `cron`, `studio_storage_guard`, `studio_trigger_guard`, `studio_vector_fdw_guard`, `meta_guard`, `extensions`, `graphql`, `graphql_public`).
- **Full DDL:** `tenant_meta_<uuid32>` owns `public` and all non-extension tables, partitioned tables, views, materialized views, foreign tables, standalone sequences, functions, procedures, enums, and domains in `public`, and has `CREATE` on the database to create new application schemas.
- **Studio UI compatibility for `CREATE SCHEMA`:** The statement `CREATE SCHEMA [IF NOT EXISTS] <user_schema> AUTHORIZATION postgres` (generated by Studio UI) is automatically rewritten to `CREATE SCHEMA [IF NOT EXISTS] <user_schema>` so the new schema is owned by `tenant_meta_<uuid32>`.
- **Protected ownership:** `ALTER ... OWNER TO` and `CREATE SCHEMA ... AUTHORIZATION` targeting protected roles (`postgres`, `supabase_admin`, `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin`, `supabase_functions_admin`, `authenticator`, `pgbouncer`, `dashboard_user`, `meta_guest`, `anon`, `authenticated`, `service_role`) or protected role prefixes (`tenant_*`, `platform_*`, `mailer_*`, `client_configuration_*`, `key_authorizer*`, `host_agent_*`) are rejected with HTTP `400`.
- **Pre-installed `pgvector`:** `vector` (`>= 0.7.0`) is pre-installed in `public` via `_supabase_template`. Extension-owned objects keep their extension owner and are skipped during `tenant_meta_<uuid32>` ownership transfer.
- **Studio AI Assistant note:** SQL executed through the AI Assistant execution endpoint (`assistant_sql.py`) is intentionally narrower than the SQL Editor: it permits only single statements targeting existing or newly created ordinary tenant-owned tables in `public`, built-in types/functions plus zero-argument `auth.uid()`/`auth.jwt()` in `anon`/`authenticated` policies, read-only inspection via `tenant_ai_reader_<uuid32>`, and explicit approval for destructive or side-effecting operations.

---

### 3.2 `storage.objects` and `storage.buckets`

Delegated DDL runs through `studio_storage_guard.execute_policy(...)`, owned by `tenant_storage_policy_<uuid32>` (which inherits `supabase_storage_admin`).

#### Allowed top-level DDL
- `ALTER TABLE [IF EXISTS] [ONLY] storage.{objects|buckets} ENABLE ROW LEVEL SECURITY;`
- `CREATE POLICY` / `ALTER POLICY` / `DROP POLICY [IF EXISTS]` (one policy per `DROP`, `RESTRICT` only — no `CASCADE`) on `storage.objects` or `storage.buckets`.
- `CREATE [OR REPLACE] TRIGGER` / `DROP TRIGGER [IF EXISTS]` (one trigger per `DROP`, no `CASCADE`) on `storage.objects` or `storage.buckets`.
- `ALTER TABLE [ONLY] storage.{objects|buckets} {ENABLE|DISABLE} TRIGGER <trigger_name>;` (explicit user trigger name only).
- `CREATE [UNIQUE] INDEX [IF NOT EXISTS] <index_name> ON [ONLY] storage.{objects|buckets} [USING {btree|hash|gin|gist|brin}] (...) [WHERE ...];`
- `DROP INDEX [IF EXISTS] storage.<managed_index>;` (one index per statement, no `CASCADE`, no `CONCURRENTLY`; only indexes recorded in `studio_storage_guard.managed_indexes` can be dropped).

#### Policy constraints (enforced in both API AST and SQL guard)
- **Explicit target roles (`TO ...`):** Required on every `CREATE POLICY` (and validated on `ALTER POLICY`). Only `anon`, `authenticated`, and `service_role` are permitted — never omitted, never `PUBLIC`, and never `postgres` or internal roles.
- **Allowed functions in `USING` / `WITH CHECK`:**
  - Zero-argument Auth identity helpers: `auth.uid()`, `auth.jwt()`, `auth.role()`, `auth.email()` (no arguments, `FILTER`, `OVER`, `DISTINCT`, `ORDER BY`, or `VARIADIC`).
  - Storage path helpers: `storage.foldername(...)`, `storage.filename(...)`, `storage.extension(...)`.
  - Schema-qualified project functions in user schemas (e.g., `public.has_bucket_access(...)`), provided they are **not** privileged `SECURITY DEFINER` functions owned by a superuser, `CREATEROLE` role, or `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin`, `supabase_functions_admin`, `postgres`, or `supabase_admin`.
  - Safe PostgreSQL built-in functions (`SAFE_BUILTINS`: aggregates/strings/JSON/dates/regex/array/encoding helpers plus `current_setting`), built-in PostgreSQL types, and built-in (`pg_catalog`) operators.
- **Table references in policy subqueries:** Must be permanent tables explicitly qualified with `public`, a user schema, `storage`, or `auth` (no database/catalog prefix). Write/DDL statements inside policy expressions are forbidden.

#### Trigger constraints (Storage & Auth)
- `CONSTRAINT TRIGGER` is forbidden.
- Target trigger function must be explicitly qualified in a user schema (e.g., `public.handle_storage_upload()`), **must be `SECURITY DEFINER`**, **must be owned by `session_user` (`tenant_meta_<uuid32>`)**, and **must not** carry `role=...` or `session_authorization=...` in `proconfig` (`SET role` / `SET session_authorization`).
- Internal triggers (system-generated or calling functions in `storage`/`auth`) cannot be replaced, dropped, or toggled. Bulk `ENABLE/DISABLE TRIGGER ALL` or `USER` is rejected.
- Optional `WHEN (...)` clauses run as the table owner (`supabase_storage_admin` / `supabase_auth_admin`), so they are restricted to safe scalar expressions using built-in types/operators, `storage.{foldername,filename,extension}`, and `SAFE_BUILTINS` **excluding `current_setting`** (no subqueries or user functions).
- **Permanent post-creation enforcement:** The superuser-owned event trigger `studio_guard_system_trigger_security` (`ON ddl_command_end` for `CREATE FUNCTION`, `ALTER FUNCTION`, `CREATE TRIGGER`) automatically rolls back any later attempt to downgrade a Storage/Auth trigger function to `SECURITY INVOKER`, reassign it to a privileged owner, or inject `SET role`/`SET session_authorization`.

#### Index constraints (Storage & Auth)
- Explicit index name is required.
- Supported access methods: `btree`, `hash`, `gin`, `gist`, `brin`.
- **`CONCURRENTLY` is forbidden** on both `CREATE INDEX` and `DROP INDEX`.
- Custom `TABLESPACE`, non-`pg_catalog` operator classes, and non-`pg_catalog` collations are forbidden.
- Index expressions and partial `WHERE` clauses follow the same safe-invoker expression rules as trigger `WHEN` clauses (built-ins excluding `current_setting`, plus `storage.{foldername,filename,extension}`).
- `DROP INDEX` succeeds only for indexes created via delegation (tracked in `studio_storage_guard.managed_indexes`); internal Storage/Auth indexes cannot be dropped.

#### Strictly forbidden on `storage.*`
- `DISABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, and `NO FORCE ROW LEVEL SECURITY`.
- Any delegated DDL on other `storage.*` tables (only `storage.objects` and `storage.buckets` are allowed).
- Schema/table structural mutations (`ADD/DROP COLUMN`, `DROP TABLE`, `TRUNCATE`, `OWNER TO`).

---

### 3.3 `auth.users` and `auth.identities`

Delegated DDL runs through `studio_storage_guard.execute_policy(...)`, owned by `tenant_storage_policy_<uuid32>` (which inherits `supabase_auth_admin`).

- **Allowed top-level DDL (strictly `auth.users` and `auth.identities` only):**
  - Triggers: `CREATE [OR REPLACE] TRIGGER`, `DROP TRIGGER [IF EXISTS]` (single trigger, no `CASCADE`), `ALTER TABLE [ONLY] auth.{users|identities} {ENABLE|DISABLE} TRIGGER <trigger_name>`.
  - Indexes: `CREATE [UNIQUE] INDEX [IF NOT EXISTS] <name> ON [ONLY] auth.{users|identities} ...` and `DROP INDEX [IF EXISTS] auth.<managed_index>` (delegation-managed indexes only).
- **All trigger & index security rules from Section 3.2 apply identically:**
  - Trigger functions MUST be user-schema-qualified, `SECURITY DEFINER`, owned by `tenant_meta_<uuid32>`, and free of `role=`/`session_authorization=` settings; continuously enforced by `studio_guard_system_trigger_security`.
  - No `CONSTRAINT TRIGGER`, no `CONCURRENTLY`, no custom `TABLESPACE`, no bulk `ALL`/`USER` trigger toggles, and no touching internal `auth.*` triggers or internal indexes.
- **Strictly forbidden on `auth.*`:**
  - **No RLS policies or RLS toggles** (`CREATE/ALTER/DROP POLICY`, `ENABLE/DISABLE/FORCE ROW LEVEL SECURITY`) on `auth.users`, `auth.identities`, or any other `auth.*` table.
  - **No delegated triggers or indexes on other `auth.*` tables** (e.g., `auth.sessions`, `auth.refresh_tokens`, `auth.mfa_factors`). Only `auth.users` and `auth.identities` are in `DELEGATED_DDL_TABLES`.
  - No table structure DDL (`ADD/DROP COLUMN`, `DROP TABLE`, `OWNER TO`).

---

### 3.4 `realtime` Schema and Publications

Realtime support combines two distinct mechanisms (PR #66 and PR #67) so projects can manage both Postgres Changes (`supabase_realtime`) and Broadcast/Presence authorization (`realtime.messages`) without superuser privileges.

#### A. Publication `supabase_realtime` (direct ownership)
- During provisioning, control-plane migration, duplication, and restore, `ALTER PUBLICATION supabase_realtime OWNER TO tenant_meta_<uuid32>` is executed **only if** `supabase_realtime` is neither `FOR ALL TABLES` (`puballtables = false`) nor schema-wide (`pg_publication_namespace` has no entries for it).
- **Allowed:** `ALTER PUBLICATION supabase_realtime ADD TABLE public.<t>`, `DROP TABLE public.<t>`, `SET TABLE ...`, `SET (publish = 'insert, update, delete')`, and toggling tables in Studio's Realtime UI (`postgres-meta` publications endpoint) for tables owned by `tenant_meta_<uuid32>`.
- **Why system schemas stay safe:** PostgreSQL natively requires the caller to own each table added to a publication and requires `SUPERUSER` for `FOR ALL TABLES` and `FOR TABLES IN SCHEMA`. Thus `tenant_meta_<uuid32>` can publish its own `public`/user-schema tables without ever adding `auth.*`, `storage.*`, `realtime.*`, or `vault.*`.
- **Forbidden:**
  - Converting `supabase_realtime` to `FOR ALL TABLES` or `FOR TABLES IN SCHEMA ...` (requires superuser -> `42501`).
  - Modifying or dropping `supabase_realtime_messages_publication` (remains platform-owned for `realtime.messages`).

#### B. Table `realtime.messages` (delegated RLS only)
- `realtime.messages` is owned by the least-privilege, non-login, zero-membership role `supabase_realtime_admin`. Provisioning, duplication, and restore automatically reconcile legacy superuser ownership of `realtime.messages` to `supabase_realtime_admin` and fail closed if an unexpected non-superuser owns it or if `supabase_realtime_admin` has any privileged attribute or role membership.
- `tenant_meta_<uuid32>` holds `USAGE` on schema `realtime` and `INSERT` on `realtime.messages` (plus default `INSERT` privileges for future tables in `realtime`) so `SECURITY DEFINER` triggers owned by `tenant_meta_<uuid32>` can invoke `SECURITY INVOKER` broadcast helpers.
- **Allowed top-level delegated DDL (NO `SET ROLE`):**
  - `ALTER TABLE [IF EXISTS] [ONLY] realtime.messages ENABLE ROW LEVEL SECURITY;`
  - `CREATE POLICY` / `ALTER POLICY` / `DROP POLICY [IF EXISTS]` (single policy, no `CASCADE`) on `realtime.messages`.
- **Exact `realtime.messages` policy constraints:**
  - Explicit `TO` role(s) required: strictly `anon`, `authenticated`, and/or `service_role` (never omitted, never `PUBLIC`, never `postgres` or `supabase_realtime_admin`).
  - Allowed functions: zero-argument `realtime.topic()` (strictly 0 arguments and no `FILTER`/`OVER`/`DISTINCT`/`ORDER BY`/`VARIADIC`), zero-argument `auth.uid()`, `auth.jwt()`, `auth.role()`, `auth.email()`, safe built-ins (`SAFE_BUILTINS`), and user-schema-qualified project functions (never privileged `SECURITY DEFINER` functions).
  - Allowed table references in subqueries: `realtime.messages`, `public.*`, user-created schemas, `storage.*`, and `auth.*` (permanent tables only).
- **Strictly forbidden on `realtime.*`:**
  - `DISABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, and `NO FORCE ROW LEVEL SECURITY` on `realtime.messages`.
  - Any policy or RLS toggle on `realtime.subscription` or individual partition tables (e.g., `realtime.messages_2026_12_15`).
  - Referencing `realtime.subscription` or `realtime.messages_*` partitions inside a policy expression.
  - Calling `storage.foldername`/`filename`/`extension`, `realtime.send(...)`, `realtime.topic('arg')`, or any other `realtime.*` function inside a `realtime.messages` policy.
  - **Any triggers or indexes** on `realtime.messages` or any other `realtime.*` table.
  - `DROP TABLE`, `DROP SCHEMA`, `DROP VIEW`, `DROP MATERIALIZED VIEW`, `DROP FOREIGN TABLE`, `DROP SEQUENCE`, `DROP FUNCTION/PROCEDURE/ROUTINE`, or `TRUNCATE` targeting schema `realtime`.
  - `SET ROLE supabase_realtime_admin` (forbidden everywhere), or placing `realtime.messages` DDL inside `SET ROLE supabase_storage_admin` / `SET ROLE supabase_auth_admin`.

---

### 3.5 `vault` and S3 Vectors FDW

- **Tenant-local Vault privileges granted to `tenant_meta_<uuid32>`:**
  - `USAGE` on schema `vault`
  - `SELECT, DELETE` on `vault.secrets`
  - `SELECT` on `vault.decrypted_secrets`
  - `EXECUTE` on `vault.create_secret(...)`, `vault.update_secret(...)`, `vault._crypto_aead_det_decrypt(...)`
- **Delegated S3 Vectors FDW DDL (rewritten by Projects API + enforced by `studio_vector_fdw_guard`):**
  - `CREATE EXTENSION [IF NOT EXISTS] wrappers [WITH SCHEMA extensions]` -> rewritten to a read-only check asserting `wrappers` is pre-installed in `extensions` (tenants cannot install extensions).
  - `CREATE FOREIGN DATA WRAPPER <name> HANDLER [extensions.]s3_vectors_fdw_handler VALIDATOR [extensions.]s3_vectors_fdw_validator` (top-level only, no direct FDW options) -> delegated via HMAC proof to `studio_vector_fdw_guard.ensure_s3_vectors_fdw(...)`, which creates/verifies the wrapper and grants `USAGE` to `tenant_meta_<uuid32>`.
  - `DROP FOREIGN DATA WRAPPER [IF EXISTS] <name>` (single wrapper, top-level only) -> delegated to `studio_vector_fdw_guard.drop_s3_vectors_fdw(...)`, which drops only wrappers using `extensions.s3_vectors_fdw_handler`.
  - `CREATE SERVER` / `ALTER SERVER` -> `endpoint_url` is pinned to `http://storage-vector-proxy:8081/fdw/<tenant_uuid>/vector` and `aws_region` is pinned to `STORAGE_S3_REGION` (default `us-east-1`). Dropping `endpoint_url` or `aws_region` via `ALTER SERVER` is forbidden. Enforced independently in PostgreSQL by superuser event trigger `studio_vector_fdw_enforce_server_endpoint` (`ON ddl_command_end` for `CREATE SERVER`, `ALTER SERVER`).
  - `IMPORT FOREIGN SCHEMA ... OPTIONS (bucket_name '...') INTO <user_schema>` -> rewritten cleanly into the target user schema.
- **Forbidden on `vault` / FDW:**
  - Any `CREATE/ALTER/DROP POLICY` or `ALTER TABLE ... ENABLE/DISABLE/FORCE ROW LEVEL SECURITY` on `vault.*`.
  - `ALTER FOREIGN DATA WRAPPER` (`AlterFdwStmt`), non-`s3_vectors_fdw` FDW creation/removal, or dynamic FDW/`CREATE SERVER`/`ALTER SERVER` DDL inside user functions.

---

### 3.6 `extensions`, `net` (`pg_net`), and `supabase_functions`

- **`extensions`:** Pre-populated in `_supabase_template` with `wrappers` (`>= 0.5.7`) and `pg_net` (with `pgvector >= 0.7.0` in `public` and `pg_graphql` in `graphql`/`graphql_public`). `tenant_meta_<uuid32>` receives `USAGE` on `extensions` and DML/sequence read privileges, but `extensions` is a reserved schema and `tenant_meta_<uuid32>` cannot install arbitrary or privileged extensions.
- **`net` (`pg_net`) and `supabase_functions`:** Configured in `servidor/volumes/db/webhooks.sql`. All privileges on `net` and `supabase_functions` are explicitly revoked from `PUBLIC`, `anon`, and `authenticated`. `USAGE` and `EXECUTE` on `SECURITY DEFINER` helpers `net.http_get`, `net.http_post`, `net.http_delete` (`search_path = net`) and `supabase_functions.http_request()` (`search_path = supabase_functions`, owned by `supabase_functions_admin`) are granted **exclusively** to `supabase_functions_admin`, `postgres`, and `service_role`. Because `tenant_meta_<uuid32>` has zero role memberships, it cannot invoke `net.*` or `supabase_functions.*` directly from the SQL Editor; runtime calls executing as `service_role` retain access. Both schemas are reserved against tenant DDL.

---

### 3.7 Protected Internal Guard Schemas and Event Triggers

The following schemas and database-global event triggers are internal platform security controls. Any direct query, function call, `CREATE`/`ALTER`/`DROP`/`RENAME`/`GRANT`, or event-trigger mutation targeting them from Studio SQL is blocked with HTTP `400` (and denied by PostgreSQL ACLs):

| Schema | Database | Event Trigger(s) | Purpose |
| --- | --- | --- | --- |
| `studio_storage_guard` | Tenant DB | — | Holds `authorities` (HMAC signing key), `managed_indexes`, `signature()`, `unquote_ident()`, and `execute_policy()` (owned by `tenant_storage_policy_<uuid32>`). Only API-rewritten signed calls may invoke `execute_policy()`. |
| `studio_trigger_guard` | Tenant DB | `studio_guard_system_trigger_security` | Superuser-owned guard preventing post-creation downgrade of Storage/Auth trigger functions to `SECURITY INVOKER`, privileged owner reassignment, or `role=`/`session_authorization=` `proconfig` injection. |
| `studio_vector_fdw_guard` | Tenant DB | `studio_vector_fdw_enforce_server_endpoint` | Superuser-owned guard for HMAC-signed `s3_vectors_fdw` wrapper lifecycle and DDL-time enforcement of pinned `endpoint_url` and `aws_region` on vector foreign servers. |
| `meta_guard` | `meta_trap` | `block_meta_guest_extension_ddl` | Superuser-owned guard blocking extension DDL for the `meta_guest` Postgres-Meta fallback role. |

---

## 4. Practical Examples: WRONG vs RIGHT

### 4.1 `storage.objects` (RLS, policies, triggers, and indexes)

**WRONG — wrapped in `DO $$ EXECUTE`, missing explicit `TO` role, `FORCE RLS`, or `CONCURRENTLY`:**

```sql
-- FAILS with PostgreSQL 42501 ("must be owner of table objects") because DO $$ bypasses the AST rewriter:
DO $$
BEGIN
  EXECUTE 'ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY';
  EXECUTE 'CREATE POLICY "user_uploads" ON storage.objects FOR INSERT TO authenticated WITH CHECK (bucket_id = ''avatars'')';
END $$;

-- FAILS with HTTP 400 (missing explicit TO anon/authenticated/service_role):
CREATE POLICY "public_read" ON storage.objects FOR SELECT USING (bucket_id = 'avatars');

-- FAILS with HTTP 400 (FORCE / DISABLE RLS and CONCURRENTLY are forbidden):
ALTER TABLE storage.objects FORCE ROW LEVEL SECURITY;
CREATE INDEX CONCURRENTLY idx_objects_bucket ON storage.objects (bucket_id);
```

**RIGHT — top-level idempotent SQL with explicit roles and safe helpers:**

```sql
ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "avatars_select_authenticated" ON storage.objects;
CREATE POLICY "avatars_select_authenticated"
  ON storage.objects
  FOR SELECT
  TO authenticated
  USING (
    bucket_id = 'avatars'
    AND (storage.foldername(name))[1] = auth.uid()::text
  );

CREATE INDEX IF NOT EXISTS idx_storage_objects_avatars_owner
  ON storage.objects (bucket_id, name)
  WHERE bucket_id = 'avatars';
```

---

### 4.2 `realtime.messages` (Broadcast / Presence RLS)

**WRONG — `DO $$ EXECUTE`, `SET ROLE supabase_realtime_admin`, `TO PUBLIC`, parameterized `realtime.topic(...)`, or touching `realtime.subscription`:**

```sql
-- FAILS with PostgreSQL 42501 ("must be owner of table messages" at inline_code_block EXECUTE):
DO $$
BEGIN
  EXECUTE 'ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY';
END $$;

-- FAILS with HTTP 400 (SET ROLE supabase_realtime_admin is never permitted):
SET ROLE supabase_realtime_admin;
CREATE POLICY "room_read" ON realtime.messages FOR SELECT TO authenticated USING (realtime.topic() = 'room:1');
RESET ROLE;

-- FAILS with HTTP 400 (TO PUBLIC, realtime.topic() with args, realtime.send(), or realtime.subscription):
CREATE POLICY "bad_public" ON realtime.messages FOR SELECT TO PUBLIC USING (true);
CREATE POLICY "bad_arg" ON realtime.messages FOR SELECT TO authenticated USING (realtime.topic('x') = 'room:1');
CREATE POLICY "bad_sub" ON realtime.subscription FOR SELECT TO authenticated USING (true);
```

**RIGHT — direct top-level SQL, no `SET ROLE`, explicit `TO` role, zero-argument `realtime.topic()`:**

```sql
ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "allow_room_members_select" ON realtime.messages;
CREATE POLICY "allow_room_members_select"
  ON realtime.messages
  FOR SELECT
  TO authenticated
  USING (
    realtime.topic() LIKE 'room:%'
    AND EXISTS (
      SELECT 1
      FROM public.room_members rm
      WHERE rm.room_topic = realtime.topic()
        AND rm.user_id = auth.uid()
    )
  );

DROP POLICY IF EXISTS "allow_room_members_insert" ON realtime.messages;
CREATE POLICY "allow_room_members_insert"
  ON realtime.messages
  FOR INSERT
  TO authenticated
  WITH CHECK (
    realtime.topic() LIKE 'room:%'
    AND EXISTS (
      SELECT 1
      FROM public.room_members rm
      WHERE rm.room_topic = realtime.topic()
        AND rm.user_id = auth.uid()
    )
  );
```

---

### 4.3 `auth.users` triggers

**WRONG — `SECURITY INVOKER` function, unqualified function name, `DO $$ EXECUTE`, or RLS policy on `auth.users`:**

```sql
-- FAILS with PostgreSQL 42501 (trigger function on auth.users MUST be SECURITY DEFINER):
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_catalog
AS $$
BEGIN
  INSERT INTO public.profiles (id) VALUES (NEW.id);
  RETURN NEW;
END;
$$;

CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW
  EXECUTE FUNCTION public.handle_new_user();

-- FAILS with HTTP 400 (RLS policies on auth.* are strictly forbidden):
CREATE POLICY "users_self" ON auth.users FOR SELECT TO authenticated USING (id = auth.uid());
```

**RIGHT — `SECURITY DEFINER` function owned by `tenant_meta_<uuid32>` + top-level trigger:**

```sql
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_catalog
AS $$
BEGIN
  INSERT INTO public.profiles (id)
  VALUES (NEW.id)
  ON CONFLICT (id) DO NOTHING;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW
  EXECUTE FUNCTION public.handle_new_user();
```

---

### 4.4 `supabase_realtime` publication (Postgres Changes)

**WRONG — `FOR ALL TABLES`, `FOR TABLES IN SCHEMA`, adding system tables, or altering `supabase_realtime_messages_publication`:**

```sql
-- FAILS with PostgreSQL 42501 (requires superuser):
ALTER PUBLICATION supabase_realtime SET TABLES IN SCHEMA public;
CREATE PUBLICATION all_pub FOR ALL TABLES;

-- FAILS with PostgreSQL 42501 (tenant_meta_* does not own auth.users or supabase_realtime_messages_publication):
ALTER PUBLICATION supabase_realtime ADD TABLE auth.users;
ALTER PUBLICATION supabase_realtime_messages_publication ADD TABLE public.messages;
```

**RIGHT — manage explicit tenant-owned tables in `supabase_realtime`:**

```sql
ALTER PUBLICATION supabase_realtime ADD TABLE public.messages;
ALTER PUBLICATION supabase_realtime SET (publish = 'insert, update, delete');
ALTER PUBLICATION supabase_realtime DROP TABLE public.messages;
```

---

## 5. Common `42501`, `400`, and `422` Errors and Fixes

| Error / Code | Layer | Root Cause | Fix |
| --- | --- | --- | --- |
| `ERROR: 42501: must be owner of table messages` (or `objects` / `users`) with `PL/pgSQL function inline_code_block ... at EXECUTE` | PostgreSQL (`42501`) | Delegated DDL was wrapped inside `DO $$ ... EXECUTE ... $$`, bypassing the Projects API AST rewriter so it ran directly as `tenant_meta_<uuid32>`. | Move the statement to **top-level SQL** outside `DO $$`. Use `ENABLE ROW LEVEL SECURITY`, `DROP POLICY IF EXISTS` + `CREATE POLICY`, or `CREATE INDEX IF NOT EXISTS` for idempotency. |
| `ERROR: 42501: must be owner of table messages` on a top-level statement | PostgreSQL (`42501`) | Legacy tenant database was not re-provisioned after `realtime.messages` creation (still owned by superuser or missing `studio_storage_guard` delegation). | Re-run tenant role provisioning / control-plane migrations (`python -m app.schema_migrations`) so `realtime.messages` ownership is reconciled to `supabase_realtime_admin` and `studio_storage_guard` is provisioned. |
| `HTTP 400: Explicitly specify anon, authenticated, or service_role in the delegated policy` / `42501` in SQL guard | Projects API (`400`) / SQL guard (`42501`) | `CREATE POLICY` / `ALTER POLICY` omitted `TO ...`, used `TO PUBLIC`, or named a privileged/internal role. | Add an explicit `TO anon`, `TO authenticated`, and/or `TO service_role` clause. |
| `HTTP 400: SET ROLE is only allowed for delegated supabase_storage_admin or supabase_auth_admin operations` or `SET ROLE inside DO $$ blocks is not permitted` | Projects API (`400`) | Attempted `SET ROLE supabase_realtime_admin`, `SET ROLE postgres`, or `SET ROLE` inside `DO $$`. | Remove `SET ROLE` for `realtime.messages` (run top-level directly); never place `SET ROLE` inside `DO $$` or use non-delegated roles. |
| `HTTP 400: Only ENABLE ROW LEVEL SECURITY is allowed on realtime.messages` / `... on delegated policy tables` | Projects API (`400`) | Attempted `DISABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, `NO FORCE ROW LEVEL SECURITY`, or another `ALTER TABLE` action on `realtime.messages`, `storage.objects`, or `storage.buckets`. | Use only `ALTER TABLE <target> ENABLE ROW LEVEL SECURITY;` and manage access through RLS policies. |
| `HTTP 400: Manage delegated policies only on storage.objects, storage.buckets, or realtime.messages` | Projects API (`400`) | Attempted `CREATE/ALTER/DROP POLICY` on `auth.users`, `auth.identities`, `realtime.subscription`, `vault.secrets`, or another system table. | RLS policy delegation applies strictly to `storage.objects`, `storage.buckets`, and `realtime.messages`. |
| `HTTP 400: Use auth.uid(), auth.jwt(), auth.role(), auth.email(), and realtime.topic() without arguments` / `Unsupported function in delegated policy` | Projects API (`400`) | Passed arguments or window/filter clauses to `realtime.topic()`/`auth.*()`, called `realtime.send(...)`, or used `storage.foldername(...)` inside a `realtime.messages` policy. | Call `realtime.topic()` and `auth.*()` with zero arguments; keep `storage.*` helpers strictly in `storage.*` policies; move custom lookup logic into a user-schema function owned by `tenant_meta_<uuid32>`. |
| `ERROR: 42501: Trigger <name> on <schema>.<table> requires a SECURITY DEFINER function owned by the project role` | SQL guard / `studio_guard_system_trigger_security` (`42501`) | Trigger on `storage.{objects,buckets}` or `auth.{users,identities}` uses `SECURITY INVOKER`, a function owned by another role, or sets `role`/`session_authorization` in `proconfig`. | Recreate the trigger function in `public` (or a user schema) as `SECURITY DEFINER` owned by `tenant_meta_<uuid32>` with `SET search_path = public, pg_catalog` (and no `SET role`). |
| `ERROR: 42501: Cannot drop internal index <schema>.<index>` | SQL guard (`42501`) | `DROP INDEX` targeted a built-in Storage/Auth index not tracked in `studio_storage_guard.managed_indexes`. | Drop only custom project indexes that were created through delegated DDL. |
| `HTTP 400: Criação de índice com CONCURRENTLY não é suportada em tabelas de Storage/Auth` | Projects API (`400`) | Used `CREATE INDEX CONCURRENTLY` or `DROP INDEX CONCURRENTLY` on `storage.*` or `auth.*`. | Omit `CONCURRENTLY` on delegated Storage/Auth index statements (delegation runs inside a transaction block). |
| `ERROR: 42501: must be superuser to create FOR ALL TABLES publication` / `must be owner of publication supabase_realtime_messages_publication` | PostgreSQL (`42501`) | Attempted schema-wide / all-tables publication or attempted to modify `supabase_realtime_messages_publication`. | Use `ALTER PUBLICATION supabase_realtime ADD TABLE public.<owned_table>;` with explicit tenant-owned tables only. |
| `ERROR: 42501: S3 Vectors foreign server <name> must use pinned endpoint_url and aws_region` | `studio_vector_fdw_enforce_server_endpoint` (`42501`) | Attempted to bypass pinned `endpoint_url` / `aws_region` on an `s3_vectors_fdw` server. | Use top-level `CREATE SERVER` / `ALTER SERVER` through Studio SQL so the Projects API pins `endpoint_url` and `aws_region` automatically. |
| `HTTP 422` (`sql_operand_types`, `sql_type_mismatch`, `sql_column_missing`, `sql_relation_missing`, `sql_not_null`, `sql_foreign_key`, `sql_check`) or `HTTP 403` (`sql_privilege_denied` for `42501`) | AI Assistant SQL / FastAPI validation (`422` / `403`) | Schema/type/constraint mismatch (`42883`, `42804`, `42703`, `42P01`, `23502`, `23503`, `23514`) or privilege error (`42501`) during AI Assistant SQL execution or API payload validation. | Verify table/column names and types in `public` before retrying; remember that the AI Assistant is restricted to ordinary `public` tables and cannot run delegated `storage`/`auth`/`realtime` DDL (use the SQL Editor for those). |
| `HTTP 503: Delegação de políticas do Storage indisponível` | Projects API (`503`) | `META_ADMIN_DSN` password is missing or invalid when deriving the tenant's HMAC delegation key. | Verify `META_ADMIN_DSN` / `META_ADMIN_DB_PASSWORD` configuration and re-run control-plane migrations. |

---

## 6. Implementation References

- Per-tenant SQL roles, ownership, publications, and schema grants: [tenant_meta_role.sql](../../servidor/api-internal/app/tenant_meta_role.sql)
- Delegated Storage/Auth/Realtime SQL guard and `studio_guard_system_trigger_security` event trigger: [studio_storage_policies.sql](../../servidor/api-internal/app/studio_storage_policies.sql)
- Studio SQL AST validator, delegated DDL rewriter, and S3 Vectors FDW pinning: [storage_policies.py](../../servidor/api-internal/app/storage_policies.py)
- S3 Vectors FDW guard and `studio_vector_fdw_enforce_server_endpoint` event trigger: [studio_vector_fdw_guard.sql](../../servidor/api-internal/app/studio_vector_fdw_guard.sql)
- Postgres-Meta query proxy (`POST /api/projects/{ref}/meta/query`): [project_insights.py](../../servidor/api-internal/app/routers/project_insights.py)
- Per-tenant Auth and PostgREST roles (`tenant_auth_*`, `tenant_rest_*`): [tenant_service_roles.sh](../../servidor/generateProject/lib/tenant_service_roles.sh)
- Telemetry reader role (`platform_reader`): [tenant_reader_role.sh](../../servidor/generateProject/lib/tenant_reader_role.sh) and [control_plane_roles.py](../../servidor/api-internal/app/control_plane_roles.py)
- Template extensions (`pgvector`, `wrappers`), `meta_trap`, `meta_guest`, and `meta_guard`: [create_template.sh](../../servidor/volumes/db/create_template.sh)
- `pg_net` (`net`) and `supabase_functions` privilege model: [webhooks.sql](../../servidor/volumes/db/webhooks.sql)
- Studio AI Assistant SQL AST rules and error mapping: [assistant_sql.py](../../servidor/api-internal/app/assistant_sql.py) and [assistant_sql_errors.py](../../servidor/api-internal/app/assistant_sql_errors.py)
