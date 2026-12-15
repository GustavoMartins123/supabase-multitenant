# Contrato de SQL, DDL e RLS por Tenant

Este documento é a especificação canônica das identidades PostgreSQL, privilégios por schema, fronteiras de DDL/RLS delegado e regras de execução SQL dentro dos bancos de cada projeto (`_supabase_<project_ref>`) no `supabase-multitenant`.

Leia em conjunto com [Tenant SQL administration](../../architecture/tenant-sql-administration.md) (derivação de credenciais e testes de isolamento), [Autenticação multi-tenant no Realtime](../09-autenticacao-multi-tenant-realtime.md) e [Storage compartilhado, S3 e Storage Vectors](storage-vectors-lifecycle.md).

---

## 1. Modelo de Roles PostgreSQL por Tenant

Cada banco de projeto é isolado por roles PostgreSQL dedicadas por tenant, indexadas pelo `tenant_uuid` canônico em 32 dígitos hexadecimais minúsculos sem hífens (`<uuid32>`), garantindo que as identidades sobrevivam a renomeações de projeto.

### Matriz de roles

| Role | Escopo | Login e Atributos | Memberships | Limites / Config de Sessão | Finalidade e Privilégios |
| --- | --- | --- | --- | --- | --- |
| `tenant_meta_<uuid32>` | Por tenant | `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOINHERIT`, `NOREPLICATION`, `BYPASSRLS` | **Zero** (toda membership em `pg_auth_members` é explicitamente revogada) | `CONNECTION LIMIT 20`, `statement_timeout = '30s'`, `lock_timeout = '10s'` | Identidade de sessão do SQL Editor do Studio e do Postgres-Meta. `CONNECT, CREATE, TEMPORARY` apenas no próprio banco do tenant. Dona de `public`, de objetos não-extensão em `public`, de schemas criados pelo usuário e de `PUBLICATION supabase_realtime`. Possui DML local em `auth`/`storage`/`extensions`, `USAGE` + `INSERT` em `realtime.messages`, acesso restrito a `vault` e `EXECUTE` nas funções de guarda assinadas por HMAC. |
| `tenant_ai_reader_<uuid32>` | Por tenant | `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOINHERIT`, `NOREPLICATION`, `NOBYPASSRLS` | **Zero** (todas as memberships revogadas) | `CONNECTION LIMIT 4`, `default_transaction_read_only = on`, `statement_timeout = '10s'`, `lock_timeout = '2s'` | Role somente leitura de inspeção do AI Assistant no Studio. `CONNECT` no banco do tenant, `USAGE` em `public` e `SELECT` nas tabelas de `public` (incluindo default privileges para tabelas criadas por `tenant_meta_<uuid32>`). |
| `tenant_auth_<uuid32>` | Por tenant | `LOGIN`, `INHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | **Apenas** `supabase_auth_admin` (`CREATEROLE` nunca é herdado no PostgreSQL) | `search_path = auth`, `idle_in_transaction_session_timeout = 60000` (60s), `log_statement = 'none'` | Role dedicada do serviço GoTrue (Auth) do projeto. `CONNECT, TEMPORARY, CREATE` apenas no próprio banco do tenant. |
| `tenant_rest_<uuid32>` | Por tenant | `LOGIN`, `NOINHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | **Apenas** `anon`, `authenticated`, `service_role` (nunca `authenticator`) | `statement_timeout = '8s'`, `lock_timeout = '8s'`, herda `session_preload_libraries` de `authenticator` | Role dedicada do PostgREST do projeto. `CONNECT, TEMPORARY` apenas no próprio banco do tenant; alterna via `SET ROLE` para `anon`, `authenticated` ou `service_role` a cada requisição. |
| `platform_reader` | Leitor compartilhado de telemetria | `LOGIN`, sem privilégios administrativos (`NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS`) | Nenhuma obrigatória | `CONNECTION LIMIT 20`, `statement_timeout = '5s'`, `idle_in_transaction_session_timeout = '15s'` | Leitor restrito de telemetria do control plane. `CONNECT` nos bancos dos tenants, `USAGE` em `auth` e `SELECT` em nível de coluna **apenas** em `auth.users(id, email, phone, email_confirmed_at, created_at, last_sign_in_at, raw_user_meta_data, is_sso_user)` e `auth.sessions(id, user_id, created_at)`. Sem acesso a hashes de senha, tokens ou tabelas de `public`. |
| `tenant_storage_policy_<uuid32>` | Helper interno de delegação por tenant | `NOLOGIN`, `INHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | **Apenas** `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin` (nunca `supabase_admin` ou `postgres`) | N/A (`NOLOGIN`) | Dona da função `SECURITY DEFINER` `studio_storage_guard.execute_policy(text, bigint, text)` no banco do tenant. Executa apenas DDL delegado validado por AST e assinado por HMAC, sem nunca conceder memberships a `tenant_meta_<uuid32>`. |
| `supabase_realtime_admin` | Dona compartilhada de menor privilégio do Realtime | `NOLOGIN`, `NOINHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOBYPASSRLS` | **Zero** (o provisionamento falha em modo fail-closed se houver qualquer atributo privilegiado ou membership) | N/A (`NOLOGIN`) | Dona canônica não-superuser de `realtime.messages`. Recebe `USAGE` em `realtime` e é concedida a `tenant_storage_policy_<uuid32>` para permitir RLS delegado em `realtime.messages` sem delegação de superuser. |

### Garantias de isolamento

- **Zero superuser e zero memberships em `tenant_meta_<uuid32>` e `tenant_ai_reader_<uuid32>`:** Como `NOINHERIT` isoladamente não impede `SET ROLE`, o provisionamento revoga explicitamente todas as linhas de `pg_auth_members` para ambas as roles. `tenant_meta_<uuid32>` não consegue escalar para `postgres`, `supabase_admin`, `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin`, `supabase_functions_admin`, `service_role` ou qualquer outra role.
- **`BYPASSRLS` é estritamente local ao tenant:** `tenant_meta_<uuid32>` possui `BYPASSRLS` apenas para suportar DML administrativo no seu próprio banco. Isso não concede acesso a outro banco, ownership de tabelas de sistema ou DDL de cluster.
- **Bloqueio de conexão em nível de database:** `CONNECT` e `TEMPORARY` são revogados de `PUBLIC` em todos os bancos do cluster (`postgres`, `_supabase`, `_supabase_template`, `template0`, `template1`, `meta_trap` e todos os `_supabase_<project_ref>`). As roles compartilhadas `authenticator` e `supabase_auth_admin` também têm `CONNECT`, `TEMPORARY` e `CREATE` revogados nos bancos de tenant assim que `tenant_rest_<uuid32>` e `tenant_auth_<uuid32>` são provisionadas.
- **Limpeza de ownership residual de `tenant_auth_*`:** Durante provisionamento, duplicação e restauração, objetos pertencentes a `tenant_auth_<uuid32>` em `auth` são reatribuídos para `supabase_auth_admin`, preservando a consistência de ownership entre operações de lifecycle.
- **Roles somente-servidor e de fallback:** `platform_meta_admin` é uma identidade exclusiva do servidor para primitivas fechadas de lifecycle (nunca usada para SQL vindo do navegador). `meta_guest` é a role ultra-restrita de fallback presa ao banco vazio `meta_trap`; consulte [Hardening do Postgres-Meta](../10-hardening-postgres-meta.md).

---

## 2. Regra de Ouro: DDL Delegado Deve Ser Top-Level

> **REGRA CRÍTICA:** Todo comando DDL delegado que atue em `storage.objects`, `storage.buckets`, `auth.users`, `auth.identities`, `realtime.messages` ou S3 Vectors FDW (`CREATE/DROP FOREIGN DATA WRAPPER`, `ALTER SERVER`) **DEVE ser escrito como instrução SQL top-level — NUNCA dentro de `DO $$ ... EXECUTE ... $$` nem dentro de função PL/pgSQL.**

### Como funciona a execução de SQL delegado

Quando o Studio executa SQL em `POST /api/projects/{ref}/meta/query`, a Projects API intercepta a requisição antes de encaminhá-la ao `postgres-meta`:

1. `storage_policies.prepare_policy_statements()` faz o parse do SQL com `pglast` em comandos AST top-level do PostgreSQL.
2. Comandos proibidos (mutação de roles/senhas, `SET SESSION AUTHORIZATION`, troca de dono para roles protegidas, manipulação dos schemas/event triggers internos de guarda, `DROP`/`TRUNCATE` indevido em `realtime`, `SET ROLE` inválido etc.) são rejeitados imediatamente com **HTTP `400`** (`StoragePolicyError`).
3. Comandos DDL delegados **top-level** permitidos são validados contra regras estritas de AST e reescritos por `rewrite_policy_statements()` em chamadas assinadas por HMAC-SHA256 com validade curta (60 segundos de TTL, aceitas até +65s no SQL, vinculadas a `session_user = tenant_meta_<uuid32>`):
   - DDL de Storage / Auth / Realtime -> `SELECT studio_storage_guard.execute_policy(<SQL decodificado de hex>, <expires>, <hmac_proof>);`
   - Criação/remoção de wrapper S3 Vectors FDW -> `SELECT studio_vector_fdw_guard.{ensure|drop}_s3_vectors_fdw(<fdw_name>, <expires>, <hmac_proof>);`
4. O SQL reescrito executa dentro da transação normal do chamador como `tenant_meta_<uuid32>`. Apenas a chamada assinada da função de guarda executa temporariamente com os privilégios restritos da dona (`tenant_storage_policy_<uuid32>` para Storage/Auth/Realtime; `studio_vector_fdw_guard` superuser estritamente para registro do wrapper `s3_vectors_fdw`).

### Por que `DO $$ ... EXECUTE ... $$` falha com `42501`

Dentro de um bloco `DO $$ ... $$`, o SQL dinâmico passado para `EXECUTE '...'` é uma string opaca dentro de um nó `DoStmt` — **não** um nó DDL top-level na AST do parser PostgreSQL.

Consequentemente:

1. O reescritor AST da Projects API **não** detecta nem reescreve o comando DDL interno para `studio_storage_guard.execute_policy(...)`.
2. O bloco `DO` passa intacto para o PostgreSQL e executa diretamente como `tenant_meta_<uuid32>`.
3. Como `tenant_meta_<uuid32>` não é dona de `realtime.messages`, `storage.objects`, `storage.buckets`, `auth.users` ou `auth.identities`, o PostgreSQL aborta com:

```text
ERROR:  42501: must be owner of table messages
CONTEXT:  SQL statement "ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY"
PL/pgSQL function inline_code_block line 5 at EXECUTE
```

Use comandos top-level nativamente idempotentes do PostgreSQL em vez de `DO $$ IF NOT EXISTS ... EXECUTE`:

- `ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY;` (já é idempotente no PostgreSQL)
- `DROP POLICY IF EXISTS "..." ON realtime.messages;` seguido de `CREATE POLICY "..." ON realtime.messages ...;`
- `DROP TRIGGER IF EXISTS ... ON auth.users;` seguido de `CREATE TRIGGER ...;` (ou `CREATE OR REPLACE TRIGGER ...;`)
- `CREATE INDEX IF NOT EXISTS ... ON storage.objects (...);`
- `DROP INDEX IF EXISTS storage.<indice_gerenciado>;`

*(A única exceção estreita em `DO $$` suportada pelo reescritor é o template oficial do Studio para `CREATE SERVER` do S3 Vectors com uma única chamada `execute format(...)` usando argumentos literais/variáveis simples, que reescreve e fixa `endpoint_url` e `aws_region` e também é validado pelo event trigger `studio_vector_fdw_enforce_server_endpoint`.)*

### Regras para `SET ROLE`

- **Wrappers de compatibilidade permitidos (apenas top-level):** `SET [LOCAL] ROLE supabase_storage_admin; ... RESET ROLE;` e `SET [LOCAL] ROLE supabase_auth_admin; ... RESET ROLE;` são aceitos **somente** em top-level envolvendo um ou mais DDLs delegados permitidos daquele mesmo schema (`storage` ou `auth`). A Projects API remove o wrapper `SET ROLE` / `RESET ROLE` e reescreve os DDLs internos em chamadas assinadas de `execute_policy(...)`. Blocos vazios, schemas incompatíveis ou comandos não delegados antes de `RESET ROLE` (ou fim de transação) falham com HTTP `400`.
- **Proibido:**
  - `SET ROLE supabase_realtime_admin` **nunca é permitido** (nem em top-level nem dentro de `DO $$`). Escreva os DDLs de `realtime.messages` diretamente em top-level sem `SET ROLE`.
  - DDLs delegados de `realtime.messages` não podem executar dentro de um bloco ativo `SET ROLE supabase_storage_admin` ou `SET ROLE supabase_auth_admin` — feche antes com `RESET ROLE`.
  - Qualquer `SET ROLE` dentro de blocos `DO $$` é rejeitado com HTTP `400`.
  - `SET SESSION AUTHORIZATION`, `CREATE/ALTER/DROP ROLE` e `GRANT`/`REVOKE` de roles são rejeitados tanto em top-level quanto dentro de corpos de `DO $$` e funções.

---

## 3. Matriz Completa de SQL e DDL por Schema

### Visão resumida

| Schema / Alvo | Dona Direta | DML como `tenant_meta_*` | DDL Permitido via Studio SQL | Proibido / Restrito |
| --- | --- | --- | --- | --- |
| `public` e schemas criados pelo usuário | `tenant_meta_<uuid32>` (exceto objetos de extensão) | Completo | DDL completo (tabelas, views, índices, triggers, funções, RLS, tipos, novos schemas de usuário) | Troca de dono para roles protegidas/internas; alterar objetos pertencentes a extensões |
| `storage.objects`, `storage.buckets` | `supabase_storage_admin` | `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `REFERENCES` + `USAGE, SELECT` em sequences | Top-level delegado: `ENABLE ROW LEVEL SECURITY`, `CREATE/ALTER/DROP POLICY`, triggers, índices, `DROP INDEX` (apenas gerenciados) | `DISABLE`/`FORCE`/`NO FORCE` RLS, `CONCURRENTLY`, `TABLESPACE` customizado, `CONSTRAINT TRIGGER`, `ENABLE/DISABLE TRIGGER ALL/USER`, DDL estrutural da tabela, outras tabelas `storage.*` |
| `auth.users`, `auth.identities` | `supabase_auth_admin` | `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `REFERENCES` + `USAGE, SELECT` em sequences | Top-level delegado: apenas triggers e índices (`DROP INDEX` apenas gerenciados) | **Sem políticas RLS nem toggles de RLS**, sem DDL delegado em outras tabelas `auth.*` (`auth.sessions` etc.), sem função de trigger `SECURITY INVOKER`, sem `CONCURRENTLY`, sem DDL estrutural |
| `realtime` (`PUBLICATION supabase_realtime` e `realtime.messages`) | Publication: `tenant_meta_<uuid32>`; `realtime.messages`: `supabase_realtime_admin` | `USAGE` em `realtime`; `INSERT` em `realtime.messages` (+ default `INSERT` em tabelas futuras) | `ALTER PUBLICATION supabase_realtime` para tabelas próprias; top-level delegado `ENABLE ROW LEVEL SECURITY` e `CREATE/ALTER/DROP POLICY` em `realtime.messages` | `FOR ALL TABLES` / `FOR TABLES IN SCHEMA` na publication; alterar `supabase_realtime_messages_publication`; `DISABLE`/`FORCE`/`NO FORCE` RLS; triggers/índices em `realtime.*`; `realtime.subscription` ou partições; `DROP`/`TRUNCATE` em `realtime`; `SET ROLE supabase_realtime_admin` |
| `vault` | Plataforma / dona da extensão | `USAGE`; `SELECT, DELETE` em `vault.secrets`; `SELECT` em `vault.decrypted_secrets`; `EXECUTE` em `create_secret`, `update_secret`, `_crypto_aead_det_decrypt` | Setup delegado do S3 Vectors FDW (check de `wrappers`, `CREATE/DROP FOREIGN DATA WRAPPER` para `s3_vectors_fdw`, `CREATE/ALTER SERVER` com endpoint/região fixados, `IMPORT FOREIGN SCHEMA`) | Qualquer política ou toggle RLS em `vault.*`, `ALTER FOREIGN DATA WRAPPER`, wrappers diferentes de `s3_vectors_fdw`, `endpoint_url`/`aws_region` não fixados |
| `extensions` | Plataforma / dona da extensão | `USAGE`; DML em tabelas + `USAGE, SELECT` em sequences | `CREATE EXTENSION [IF NOT EXISTS] wrappers [WITH SCHEMA extensions]` (reescrito para validação de pré-instalação) | Schema reservado (sem DDL de usuário); instalar extensões arbitrárias ou privilegiadas |
| `net` (`pg_net`), `supabase_functions` | `supabase_admin` / `supabase_functions_admin` | Nenhum diretamente como `tenant_meta_<uuid32>` (concedido apenas a `supabase_functions_admin`, `postgres`, `service_role`) | Nenhum (schemas reservados) | Execução direta por `tenant_meta_*`, `anon`, `authenticated` ou `PUBLIC`; qualquer DDL |
| `studio_storage_guard`, `studio_trigger_guard`, `studio_vector_fdw_guard`, `meta_guard` | Superuser / `tenant_storage_policy_<uuid32>` (apenas `execute_policy`) | Nenhum (tabelas explicitamente revogadas de `tenant_meta_*`) | Estritamente proibido | Qualquer consulta direta, chamada de função, DDL, `GRANT`, `RENAME` ou `ALTER/DROP EVENT TRIGGER` |

---

### 3.1 `public` e schemas criados pelo usuário

- **Definição de schema de usuário:** Qualquer nome de schema não vazio que não comece com `pg_` e não esteja em `RESERVED_SCHEMAS` (`pg_catalog`, `pg_toast`, `information_schema`, `storage`, `auth`, `realtime`, `_realtime`, `_analytics`, `net`, `supabase_functions`, `vault`, `pgsodium`, `cron`, `studio_storage_guard`, `studio_trigger_guard`, `studio_vector_fdw_guard`, `meta_guard`, `extensions`, `graphql`, `graphql_public`).
- **DDL completo:** `tenant_meta_<uuid32>` é dona de `public` e de todas as tabelas, tabelas particionadas, views, materialized views, foreign tables, sequences independentes, funções, procedures, enums e domains que não pertençam a extensões em `public`, além de possuir `CREATE` no banco para criar novos schemas de aplicação.
- **Compatibilidade do Studio para `CREATE SCHEMA`:** O comando `CREATE SCHEMA [IF NOT EXISTS] <user_schema> AUTHORIZATION postgres` (emitido pela UI do Studio) é reescrito automaticamente para `CREATE SCHEMA [IF NOT EXISTS] <user_schema>`, ficando sob ownership de `tenant_meta_<uuid32>`.
- **Ownership protegido:** `ALTER ... OWNER TO` e `CREATE SCHEMA ... AUTHORIZATION` apontando para roles protegidas (`postgres`, `supabase_admin`, `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin`, `supabase_functions_admin`, `authenticator`, `pgbouncer`, `dashboard_user`, `meta_guest`, `anon`, `authenticated`, `service_role`) ou prefixos protegidos (`tenant_*`, `platform_*`, `mailer_*`, `client_configuration_*`, `key_authorizer*`, `host_agent_*`) são rejeitados com HTTP `400`.
- **`pgvector` pré-instalado:** `vector` (`>= 0.7.0`) vem pré-instalado em `public` via `_supabase_template`. Objetos pertencentes a extensões mantêm a dona da extensão e não são transferidos para `tenant_meta_<uuid32>`.
- **Nota sobre o AI Assistant do Studio:** O endpoint de execução SQL do AI Assistant (`assistant_sql.py`) é intencionalmente mais restrito que o SQL Editor: permite apenas um comando por vez em tabelas comuns de `public` pertencentes ao tenant, tipos/funções nativos + `auth.uid()`/`auth.jwt()` sem argumentos em políticas para `anon`/`authenticated`, inspeção somente leitura via `tenant_ai_reader_<uuid32>` e aprovação explícita para operações destrutivas ou com efeitos colaterais.

---

### 3.2 `storage.objects` e `storage.buckets`

O DDL delegado executa via `studio_storage_guard.execute_policy(...)`, de propriedade de `tenant_storage_policy_<uuid32>` (que herda `supabase_storage_admin`).

#### DDL top-level permitido
- `ALTER TABLE [IF EXISTS] [ONLY] storage.{objects|buckets} ENABLE ROW LEVEL SECURITY;`
- `CREATE POLICY` / `ALTER POLICY` / `DROP POLICY [IF EXISTS]` (uma política por `DROP`, apenas `RESTRICT` — sem `CASCADE`) em `storage.objects` ou `storage.buckets`.
- `CREATE [OR REPLACE] TRIGGER` / `DROP TRIGGER [IF EXISTS]` (um trigger por `DROP`, sem `CASCADE`) em `storage.objects` ou `storage.buckets`.
- `ALTER TABLE [ONLY] storage.{objects|buckets} {ENABLE|DISABLE} TRIGGER <nome_do_trigger>;` (apenas nome explícito de trigger do projeto).
- `CREATE [UNIQUE] INDEX [IF NOT EXISTS] <nome_indice> ON [ONLY] storage.{objects|buckets} [USING {btree|hash|gin|gist|brin}] (...) [WHERE ...];`
- `DROP INDEX [IF EXISTS] storage.<indice_gerenciado>;` (um índice por vez, sem `CASCADE`, sem `CONCURRENTLY`; apenas índices registrados em `studio_storage_guard.managed_indexes` podem ser removidos).

#### Restrições de políticas (validadas na AST da API e no guard SQL)
- **Roles alvo explícitas (`TO ...`):** Obrigatórias em todo `CREATE POLICY` (e validadas em `ALTER POLICY`). Apenas `anon`, `authenticated` e `service_role` são aceitas — nunca omitidas, nunca `PUBLIC` e nunca `postgres` ou roles internas.
- **Funções permitidas em `USING` / `WITH CHECK`:**
  - Helpers de identidade Auth sem argumentos: `auth.uid()`, `auth.jwt()`, `auth.role()`, `auth.email()` (sem argumentos, `FILTER`, `OVER`, `DISTINCT`, `ORDER BY` ou `VARIADIC`).
  - Helpers de caminho do Storage: `storage.foldername(...)`, `storage.filename(...)`, `storage.extension(...)`.
  - Funções do projeto qualificadas com schema de usuário (ex.: `public.has_bucket_access(...)`), desde que **não** sejam funções `SECURITY DEFINER` privilegiadas pertencentes a superuser, role com `CREATEROLE`, ou `supabase_storage_admin`, `supabase_auth_admin`, `supabase_realtime_admin`, `supabase_functions_admin`, `postgres` ou `supabase_admin`.
  - Funções nativas seguras do PostgreSQL (`SAFE_BUILTINS`: agregações, strings, JSON, datas, regex, arrays, codificação e `current_setting`), tipos nativos do PostgreSQL e operadores nativos (`pg_catalog`).
- **Tabelas em subqueries de políticas:** Devem ser tabelas permanentes explicitamente qualificadas em `public`, schema de usuário, `storage` ou `auth` (sem prefixo de catálogo/banco). Comandos de escrita ou DDL dentro de expressões de política são proibidos.

#### Restrições de triggers (Storage e Auth)
- `CONSTRAINT TRIGGER` é proibido.
- A função do trigger deve ser qualificada com um schema de usuário (ex.: `public.handle_storage_upload()`), **deve ser `SECURITY DEFINER`**, **deve pertencer a `session_user` (`tenant_meta_<uuid32>`)** e **não pode** definir `role=...` nem `session_authorization=...` em `proconfig` (`SET role` / `SET session_authorization`).
- Triggers internos (do sistema ou que chamam funções em `storage`/`auth`) não podem ser substituídos, removidos ou alternados. `ENABLE/DISABLE TRIGGER ALL` ou `USER` é rejeitado.
- Cláusulas `WHEN (...)` opcionais executam como a dona da tabela (`supabase_storage_admin` / `supabase_auth_admin`), por isso ficam restritas a expressões escalares seguras com tipos/operadores nativos, `storage.{foldername,filename,extension}` e `SAFE_BUILTINS` **exceto `current_setting`** (sem subqueries nem funções de usuário).
- **Proteção permanente pós-criação:** O event trigger `studio_guard_system_trigger_security` (pertencente a superuser, `ON ddl_command_end` para `CREATE FUNCTION`, `ALTER FUNCTION`, `CREATE TRIGGER`) reverte automaticamente qualquer tentativa posterior de rebaixar uma função de trigger em Storage/Auth para `SECURITY INVOKER`, transferi-la para dona privilegiada ou injetar `SET role`/`SET session_authorization`.

#### Restrições de índices (Storage e Auth)
- Nome explícito do índice é obrigatório.
- Métodos permitidos: `btree`, `hash`, `gin`, `gist`, `brin`.
- **`CONCURRENTLY` é proibido** tanto em `CREATE INDEX` quanto em `DROP INDEX`.
- `TABLESPACE` customizado, operator classes fora de `pg_catalog` e collations fora de `pg_catalog` são proibidos.
- Expressões de índice e cláusulas `WHERE` seguem as mesmas regras de expressão segura de `WHEN` (funções nativas exceto `current_setting`, mais `storage.{foldername,filename,extension}`).
- `DROP INDEX` só funciona para índices criados via delegação (registrados em `studio_storage_guard.managed_indexes`); índices internos de Storage/Auth não podem ser removidos.

#### Estritamente proibido em `storage.*`
- `DISABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY` e `NO FORCE ROW LEVEL SECURITY`.
- Qualquer DDL delegado em outras tabelas `storage.*` (apenas `storage.objects` e `storage.buckets` são permitidas).
- Alterações estruturais de tabela (`ADD/DROP COLUMN`, `DROP TABLE`, `TRUNCATE`, `OWNER TO`).

---

### 3.3 `auth.users` e `auth.identities`

O DDL delegado executa via `studio_storage_guard.execute_policy(...)`, de propriedade de `tenant_storage_policy_<uuid32>` (que herda `supabase_auth_admin`).

- **DDL top-level permitido (estritamente apenas `auth.users` e `auth.identities`):**
  - Triggers: `CREATE [OR REPLACE] TRIGGER`, `DROP TRIGGER [IF EXISTS]` (um trigger por vez, sem `CASCADE`), `ALTER TABLE [ONLY] auth.{users|identities} {ENABLE|DISABLE} TRIGGER <nome_do_trigger>`.
  - Índices: `CREATE [UNIQUE] INDEX [IF NOT EXISTS] <nome> ON [ONLY] auth.{users|identities} ...` e `DROP INDEX [IF EXISTS] auth.<indice_gerenciado>` (apenas índices gerenciados por delegação).
- **Todas as regras de segurança de triggers e índices da Seção 3.2 aplicam-se igualmente:**
  - Funções de trigger DEVEM ser qualificadas em schema de usuário, `SECURITY DEFINER`, de propriedade de `tenant_meta_<uuid32>` e sem `role=`/`session_authorization=` em `proconfig`, protegidas continuamente por `studio_guard_system_trigger_security`.
  - Sem `CONSTRAINT TRIGGER`, sem `CONCURRENTLY`, sem `TABLESPACE` customizado, sem toggles em massa `ALL`/`USER`, e sem tocar em triggers ou índices internos de `auth.*`.
- **Estritamente proibido em `auth.*`:**
  - **Sem políticas RLS nem toggles de RLS** (`CREATE/ALTER/DROP POLICY`, `ENABLE/DISABLE/FORCE ROW LEVEL SECURITY`) em `auth.users`, `auth.identities` ou qualquer outra tabela `auth.*`.
  - **Sem triggers ou índices delegados em outras tabelas `auth.*`** (ex.: `auth.sessions`, `auth.refresh_tokens`, `auth.mfa_factors`). Apenas `auth.users` e `auth.identities` fazem parte de `DELEGATED_DDL_TABLES`.
  - Sem DDL estrutural (`ADD/DROP COLUMN`, `DROP TABLE`, `OWNER TO`).

---

### 3.4 Schema `realtime` e Publications

O suporte ao Realtime combina dois mecanismos distintos (PR #66 e PR #67) para permitir que projetos gerenciem tanto Postgres Changes (`supabase_realtime`) quanto autorização de Broadcast/Presence (`realtime.messages`) sem privilégios de superuser.

#### A. Publication `supabase_realtime` (ownership direto)
- Durante provisionamento, migrations do control plane, duplicação e restauração, `ALTER PUBLICATION supabase_realtime OWNER TO tenant_meta_<uuid32>` é executado **apenas quando** `supabase_realtime` não é `FOR ALL TABLES` (`puballtables = false`) nem baseada em schema inteiro (`pg_publication_namespace` sem registros para ela).
- **Permitido:** `ALTER PUBLICATION supabase_realtime ADD TABLE public.<t>`, `DROP TABLE public.<t>`, `SET TABLE ...`, `SET (publish = 'insert, update, delete')` e habilitar/desabilitar tabelas pela UI de Realtime no Studio (endpoint de publications do `postgres-meta`) para tabelas pertencentes a `tenant_meta_<uuid32>`.
- **Por que schemas de sistema permanecem protegidos:** O PostgreSQL exige nativamente que o chamador seja dono de cada tabela adicionada à publication e exige `SUPERUSER` para `FOR ALL TABLES` e `FOR TABLES IN SCHEMA`. Assim, `tenant_meta_<uuid32>` gerencia apenas tabelas próprias em `public`/schemas de usuário sem jamais incluir `auth.*`, `storage.*`, `realtime.*` ou `vault.*`.
- **Proibido:**
  - Converter `supabase_realtime` para `FOR ALL TABLES` ou `FOR TABLES IN SCHEMA ...` (exige superuser -> `42501`).
  - Alterar ou remover `supabase_realtime_messages_publication` (permanece sob ownership da plataforma para `realtime.messages`).

#### B. Tabela `realtime.messages` (apenas RLS delegado)
- `realtime.messages` pertence à role de menor privilégio `supabase_realtime_admin` (`NOLOGIN`, zero memberships). Provisionamento, duplicação e restauração reconciliam automaticamente o ownership legado de superuser de `realtime.messages` para `supabase_realtime_admin` e falham em modo fail-closed se uma role não-superuser inesperada for dona da tabela ou se `supabase_realtime_admin` possuir qualquer atributo privilegiado ou membership.
- `tenant_meta_<uuid32>` recebe `USAGE` em `realtime` e `INSERT` em `realtime.messages` (além de default `INSERT` em tabelas futuras de `realtime`) para que triggers `SECURITY DEFINER` pertencentes a `tenant_meta_<uuid32>` possam chamar helpers `SECURITY INVOKER` de broadcast.
- **DDL top-level delegado permitido (SEM `SET ROLE`):**
  - `ALTER TABLE [IF EXISTS] [ONLY] realtime.messages ENABLE ROW LEVEL SECURITY;`
  - `CREATE POLICY` / `ALTER POLICY` / `DROP POLICY [IF EXISTS]` (uma política por vez, sem `CASCADE`) em `realtime.messages`.
- **Restrições exatas de políticas em `realtime.messages`:**
  - Cláusula `TO` explícita obrigatória: estritamente `anon`, `authenticated` e/ou `service_role` (nunca omitida, nunca `PUBLIC`, nunca `postgres` ou `supabase_realtime_admin`).
  - Funções permitidas: `realtime.topic()` sem argumentos (estritamente 0 argumentos e sem `FILTER`/`OVER`/`DISTINCT`/`ORDER BY`/`VARIADIC`), `auth.uid()`, `auth.jwt()`, `auth.role()`, `auth.email()` sem argumentos, funções nativas seguras (`SAFE_BUILTINS`) e funções do projeto qualificadas em schema de usuário (nunca funções `SECURITY DEFINER` privilegiadas).
  - Tabelas permitidas em subqueries: `realtime.messages`, `public.*`, schemas criados pelo usuário, `storage.*` e `auth.*` (apenas tabelas permanentes).
- **Estritamente proibido em `realtime.*`:**
  - `DISABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY` e `NO FORCE ROW LEVEL SECURITY` em `realtime.messages`.
  - Qualquer política ou toggle RLS em `realtime.subscription` ou em partições individuais (ex.: `realtime.messages_2026_12_15`).
  - Referenciar `realtime.subscription` ou partições `realtime.messages_*` dentro de uma política.
  - Chamar `storage.foldername`/`filename`/`extension`, `realtime.send(...)`, `realtime.topic('arg')` ou qualquer outra função `realtime.*` em uma política de `realtime.messages`.
  - **Qualquer trigger ou índice** em `realtime.messages` ou em qualquer outra tabela de `realtime.*`.
  - `DROP TABLE`, `DROP SCHEMA`, `DROP VIEW`, `DROP MATERIALIZED VIEW`, `DROP FOREIGN TABLE`, `DROP SEQUENCE`, `DROP FUNCTION/PROCEDURE/ROUTINE` ou `TRUNCATE` no schema `realtime`.
  - `SET ROLE supabase_realtime_admin` (proibido em qualquer contexto), ou colocar DDL de `realtime.messages` dentro de `SET ROLE supabase_storage_admin` / `SET ROLE supabase_auth_admin`.

---

### 3.5 `vault` e S3 Vectors FDW

- **Privilégios locais do Vault concedidos a `tenant_meta_<uuid32>`:**
  - `USAGE` no schema `vault`
  - `SELECT, DELETE` em `vault.secrets`
  - `SELECT` em `vault.decrypted_secrets`
  - `EXECUTE` em `vault.create_secret(...)`, `vault.update_secret(...)` e `vault._crypto_aead_det_decrypt(...)`
- **DDL delegado de S3 Vectors FDW (reescrito pela Projects API + validado por `studio_vector_fdw_guard`):**
  - `CREATE EXTENSION [IF NOT EXISTS] wrappers [WITH SCHEMA extensions]` -> reescrito para uma verificação somente leitura confirmando que `wrappers` está pré-instalada em `extensions` (tenants não podem instalar extensões).
  - `CREATE FOREIGN DATA WRAPPER <nome> HANDLER [extensions.]s3_vectors_fdw_handler VALIDATOR [extensions.]s3_vectors_fdw_validator` (apenas top-level, sem opções diretas no FDW) -> delegado via prova HMAC para `studio_vector_fdw_guard.ensure_s3_vectors_fdw(...)`, que cria/valida o wrapper e concede `USAGE` a `tenant_meta_<uuid32>`.
  - `DROP FOREIGN DATA WRAPPER [IF EXISTS] <nome>` (um wrapper por vez, top-level) -> delegado para `studio_vector_fdw_guard.drop_s3_vectors_fdw(...)`, removendo apenas wrappers vinculados a `extensions.s3_vectors_fdw_handler`.
  - `CREATE SERVER` / `ALTER SERVER` -> fixa `endpoint_url` para `http://storage-vector-proxy:8081/fdw/<tenant_uuid>/vector` e `aws_region` para `STORAGE_S3_REGION` (padrão `us-east-1`). Remover `endpoint_url` ou `aws_region` via `ALTER SERVER` é proibido. Imposto também no PostgreSQL pelo event trigger de superuser `studio_vector_fdw_enforce_server_endpoint` (`ON ddl_command_end` para `CREATE SERVER`, `ALTER SERVER`).
  - `IMPORT FOREIGN SCHEMA ... OPTIONS (bucket_name '...') INTO <user_schema>` -> reescrito para importar o bucket no schema de usuário indicado.
- **Proibido em `vault` / FDW:**
  - Qualquer `CREATE/ALTER/DROP POLICY` ou `ALTER TABLE ... ENABLE/DISABLE/FORCE ROW LEVEL SECURITY` em `vault.*`.
  - `ALTER FOREIGN DATA WRAPPER` (`AlterFdwStmt`), criação/remoção de FDWs que não sejam `s3_vectors_fdw`, ou DDL dinâmico de FDW/`CREATE SERVER`/`ALTER SERVER` dentro de funções de usuário.

---

### 3.6 `extensions`, `net` (`pg_net`) e `supabase_functions`

- **`extensions`:** Pré-populado em `_supabase_template` com `wrappers` (`>= 0.5.7`) e `pg_net` (além de `pgvector >= 0.7.0` em `public` e `pg_graphql` em `graphql`/`graphql_public`). `tenant_meta_<uuid32>` recebe `USAGE` em `extensions` e privilégios de DML/leitura de sequences, mas `extensions` é um schema reservado e `tenant_meta_<uuid32>` não pode instalar extensões arbitrárias ou privilegiadas.
- **`net` (`pg_net`) e `supabase_functions`:** Configurados em `servidor/volumes/db/webhooks.sql`. Todos os privilégios em `net` e `supabase_functions` são explicitamente revogados de `PUBLIC`, `anon` e `authenticated`. `USAGE` e `EXECUTE` nos helpers `SECURITY DEFINER` `net.http_get`, `net.http_post`, `net.http_delete` (`search_path = net`) e `supabase_functions.http_request()` (`search_path = supabase_functions`, de propriedade de `supabase_functions_admin`) são concedidos **exclusivamente** a `supabase_functions_admin`, `postgres` e `service_role`. Como `tenant_meta_<uuid32>` tem zero memberships, não pode invocar `net.*` nem `supabase_functions.*` diretamente pelo SQL Editor; chamadas em runtime executando como `service_role` mantêm acesso. Ambos os schemas são reservados contra DDL de tenant.

---

### 3.7 Schemas e Event Triggers Internos de Guarda Protegidos

Os schemas e event triggers abaixo são controles internos de segurança da plataforma. Qualquer consulta direta, chamada de função, `CREATE`/`ALTER`/`DROP`/`RENAME`/`GRANT` ou mutação de event trigger vinda do SQL do Studio é bloqueada com HTTP `400` (e negada pelas ACLs do PostgreSQL):

| Schema | Banco | Event Trigger(s) | Finalidade |
| --- | --- | --- | --- |
| `studio_storage_guard` | Banco do tenant | — | Armazena `authorities` (chave HMAC), `managed_indexes`, `signature()`, `unquote_ident()` e `execute_policy()` (dona: `tenant_storage_policy_<uuid32>`). Somente chamadas assinadas reescritas pela API podem invocar `execute_policy()`. |
| `studio_trigger_guard` | Banco do tenant | `studio_guard_system_trigger_security` | Guarda de superuser que impede rebaixamento posterior de funções de trigger em Storage/Auth para `SECURITY INVOKER`, reatribuição para dona privilegiada ou injeção de `role=`/`session_authorization=` em `proconfig`. |
| `studio_vector_fdw_guard` | Banco do tenant | `studio_vector_fdw_enforce_server_endpoint` | Guarda de superuser para ciclo de vida assinado por HMAC de wrappers `s3_vectors_fdw` e imposição em tempo de DDL de `endpoint_url` e `aws_region` fixados nos foreign servers vetoriais. |
| `meta_guard` | `meta_trap` | `block_meta_guest_extension_ddl` | Guarda de superuser que bloqueia DDL de extensões para a role de fallback `meta_guest` do Postgres-Meta. |

---

## 4. Exemplos Práticos: ERRADO vs CERTO

### 4.1 `storage.objects` (RLS, políticas, triggers e índices)

**ERRADO — dentro de `DO $$ EXECUTE`, sem `TO` explícito, `FORCE RLS` ou `CONCURRENTLY`:**

```sql
-- FALHA com PostgreSQL 42501 ("must be owner of table objects") porque DO $$ ignora o reescritor AST:
DO $$
BEGIN
  EXECUTE 'ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY';
  EXECUTE 'CREATE POLICY "user_uploads" ON storage.objects FOR INSERT TO authenticated WITH CHECK (bucket_id = ''avatars'')';
END $$;

-- FALHA com HTTP 400 (falta TO anon/authenticated/service_role explícito):
CREATE POLICY "public_read" ON storage.objects FOR SELECT USING (bucket_id = 'avatars');

-- FALHA com HTTP 400 (FORCE / DISABLE RLS e CONCURRENTLY são proibidos):
ALTER TABLE storage.objects FORCE ROW LEVEL SECURITY;
CREATE INDEX CONCURRENTLY idx_objects_bucket ON storage.objects (bucket_id);
```

**CERTO — SQL top-level idempotente com roles explícitas e helpers permitidos:**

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

### 4.2 `realtime.messages` (RLS de Broadcast / Presence)

**ERRADO — `DO $$ EXECUTE`, `SET ROLE supabase_realtime_admin`, `TO PUBLIC`, `realtime.topic(...)` com argumento ou alvo `realtime.subscription`:**

```sql
-- FALHA com PostgreSQL 42501 ("must be owner of table messages" em inline_code_block EXECUTE):
DO $$
BEGIN
  EXECUTE 'ALTER TABLE realtime.messages ENABLE ROW LEVEL SECURITY';
END $$;

-- FALHA com HTTP 400 (SET ROLE supabase_realtime_admin nunca é permitido):
SET ROLE supabase_realtime_admin;
CREATE POLICY "room_read" ON realtime.messages FOR SELECT TO authenticated USING (realtime.topic() = 'room:1');
RESET ROLE;

-- FALHA com HTTP 400 (TO PUBLIC, realtime.topic() com argumento, realtime.send() ou realtime.subscription):
CREATE POLICY "bad_public" ON realtime.messages FOR SELECT TO PUBLIC USING (true);
CREATE POLICY "bad_arg" ON realtime.messages FOR SELECT TO authenticated USING (realtime.topic('x') = 'room:1');
CREATE POLICY "bad_sub" ON realtime.subscription FOR SELECT TO authenticated USING (true);
```

**CERTO — SQL top-level direto, sem `SET ROLE`, role `TO` explícita e `realtime.topic()` sem argumentos:**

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

### 4.3 Triggers em `auth.users`

**ERRADO — função `SECURITY INVOKER`, nome não qualificado, `DO $$ EXECUTE` ou política RLS em `auth.users`:**

```sql
-- FALHA com PostgreSQL 42501 (função de trigger em auth.users DEVE ser SECURITY DEFINER):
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

-- FALHA com HTTP 400 (políticas RLS em auth.* são estritamente proibidas):
CREATE POLICY "users_self" ON auth.users FOR SELECT TO authenticated USING (id = auth.uid());
```

**CERTO — função `SECURITY DEFINER` pertencente a `tenant_meta_<uuid32>` + trigger top-level:**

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

### 4.4 Publication `supabase_realtime` (Postgres Changes)

**ERRADO — `FOR ALL TABLES`, `FOR TABLES IN SCHEMA`, tabelas de sistema ou alterar `supabase_realtime_messages_publication`:**

```sql
-- FALHA com PostgreSQL 42501 (exige superuser):
ALTER PUBLICATION supabase_realtime SET TABLES IN SCHEMA public;
CREATE PUBLICATION all_pub FOR ALL TABLES;

-- FALHA com PostgreSQL 42501 (tenant_meta_* não é dona de auth.users nem de supabase_realtime_messages_publication):
ALTER PUBLICATION supabase_realtime ADD TABLE auth.users;
ALTER PUBLICATION supabase_realtime_messages_publication ADD TABLE public.messages;
```

**CERTO — gerenciar explicitamente tabelas pertencentes ao tenant em `supabase_realtime`:**

```sql
ALTER PUBLICATION supabase_realtime ADD TABLE public.messages;
ALTER PUBLICATION supabase_realtime SET (publish = 'insert, update, delete');
ALTER PUBLICATION supabase_realtime DROP TABLE public.messages;
```

---

## 5. Erros Comuns `42501`, `400` e `422` e Como Corrigir

| Erro / Código | Camada | Causa Raiz | Correção |
| --- | --- | --- | --- |
| `ERROR: 42501: must be owner of table messages` (ou `objects` / `users`) com `PL/pgSQL function inline_code_block ... at EXECUTE` | PostgreSQL (`42501`) | O DDL delegado foi colocado dentro de `DO $$ ... EXECUTE ... $$`, contornando o reescritor AST da Projects API e executando diretamente como `tenant_meta_<uuid32>`. | Mova o comando para **SQL top-level** fora de `DO $$`. Use `ENABLE ROW LEVEL SECURITY`, `DROP POLICY IF EXISTS` + `CREATE POLICY` ou `CREATE INDEX IF NOT EXISTS` para idempotência. |
| `ERROR: 42501: must be owner of table messages` em comando top-level | PostgreSQL (`42501`) | Banco legado não foi reprovisionado após a criação de `realtime.messages` (ainda sob ownership de superuser ou sem a guarda `studio_storage_guard` atualizada). | Reexecute o provisionamento/migrations do control plane (`python -m app.schema_migrations`) para reconciliar `realtime.messages` para `supabase_realtime_admin` e atualizar `studio_storage_guard`. |
| `HTTP 400: Explicitly specify anon, authenticated, or service_role in the delegated policy` / `42501` no guard SQL | Projects API (`400`) / guard SQL (`42501`) | `CREATE POLICY` / `ALTER POLICY` omitiu `TO ...`, usou `TO PUBLIC` ou informou role privilegiada/interna. | Informe explicitamente `TO anon`, `TO authenticated` e/ou `TO service_role`. |
| `HTTP 400: SET ROLE is only allowed for delegated supabase_storage_admin or supabase_auth_admin operations` ou `SET ROLE inside DO $$ blocks is not permitted` | Projects API (`400`) | Tentativa de usar `SET ROLE supabase_realtime_admin`, `SET ROLE postgres` ou `SET ROLE` dentro de `DO $$`. | Remova `SET ROLE` em comandos de `realtime.messages` (execute diretamente em top-level); nunca coloque `SET ROLE` dentro de `DO $$` nem use roles não delegadas. |
| `HTTP 400: Only ENABLE ROW LEVEL SECURITY is allowed on realtime.messages` / `... on delegated policy tables` | Projects API (`400`) | Tentativa de `DISABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, `NO FORCE ROW LEVEL SECURITY` ou outra alteração em `realtime.messages`, `storage.objects` ou `storage.buckets`. | Use somente `ALTER TABLE <alvo> ENABLE ROW LEVEL SECURITY;` e controle o acesso via políticas RLS. |
| `HTTP 400: Manage delegated policies only on storage.objects, storage.buckets, or realtime.messages` | Projects API (`400`) | Tentativa de `CREATE/ALTER/DROP POLICY` em `auth.users`, `auth.identities`, `realtime.subscription`, `vault.secrets` ou outra tabela de sistema. | A delegação de políticas RLS aplica-se estritamente a `storage.objects`, `storage.buckets` e `realtime.messages`. |
| `HTTP 400: Use auth.uid(), auth.jwt(), auth.role(), auth.email(), and realtime.topic() without arguments` / `Unsupported function in delegated policy` | Projects API (`400`) | Passou argumentos ou cláusulas de agregação/janela para `realtime.topic()`/`auth.*()`, chamou `realtime.send(...)` ou usou `storage.foldername(...)` em uma política de `realtime.messages`. | Chame `realtime.topic()` e `auth.*()` sem argumentos; use helpers `storage.*` apenas em políticas de `storage.*`; mova consultas auxiliares para uma função em schema de usuário pertencente a `tenant_meta_<uuid32>`. |
| `ERROR: 42501: Trigger <nome> on <schema>.<tabela> requires a SECURITY DEFINER function owned by the project role` | Guard SQL / `studio_guard_system_trigger_security` (`42501`) | Trigger em `storage.{objects,buckets}` ou `auth.{users,identities}` usa `SECURITY INVOKER`, função de outra dona ou define `role`/`session_authorization` em `proconfig`. | Recrie a função do trigger em `public` (ou schema de usuário) como `SECURITY DEFINER`, de propriedade de `tenant_meta_<uuid32>`, com `SET search_path = public, pg_catalog` (e sem `SET role`). |
| `ERROR: 42501: Cannot drop internal index <schema>.<indice>` | Guard SQL (`42501`) | `DROP INDEX` tentou remover um índice interno de Storage/Auth não registrado em `studio_storage_guard.managed_indexes`. | Remova apenas índices customizados do projeto criados por meio de DDL delegado. |
| `HTTP 400: Criação de índice com CONCURRENTLY não é suportada em tabelas de Storage/Auth` | Projects API (`400`) | Uso de `CREATE INDEX CONCURRENTLY` ou `DROP INDEX CONCURRENTLY` em `storage.*` ou `auth.*`. | Remova `CONCURRENTLY` dos comandos de índice delegados de Storage/Auth (a delegação executa dentro de transação). |
| `ERROR: 42501: must be superuser to create FOR ALL TABLES publication` / `must be owner of publication supabase_realtime_messages_publication` | PostgreSQL (`42501`) | Tentativa de criar/alterar publication `FOR ALL TABLES` / `FOR TABLES IN SCHEMA` ou modificar `supabase_realtime_messages_publication`. | Use `ALTER PUBLICATION supabase_realtime ADD TABLE public.<tabela_propria>;` apenas com tabelas pertencentes ao tenant. |
| `ERROR: 42501: S3 Vectors foreign server <nome> must use pinned endpoint_url and aws_region` | `studio_vector_fdw_enforce_server_endpoint` (`42501`) | Tentativa de burlar `endpoint_url` ou `aws_region` fixados em um servidor `s3_vectors_fdw`. | Use `CREATE SERVER` / `ALTER SERVER` top-level pelo Studio SQL para que a Projects API fixe automaticamente `endpoint_url` e `aws_region`. |
| `HTTP 422` (`sql_operand_types`, `sql_type_mismatch`, `sql_column_missing`, `sql_relation_missing`, `sql_not_null`, `sql_foreign_key`, `sql_check`) ou `HTTP 403` (`sql_privilege_denied` para `42501`) | AI Assistant SQL / validação FastAPI (`422` / `403`) | Erro de tipo/coluna/tabela/constraint (`42883`, `42804`, `42703`, `42P01`, `23502`, `23503`, `23514`) ou permissão (`42501`) na execução do AI Assistant ou validação de payload. | Confira nomes e tipos em `public` antes de tentar novamente; lembre-se de que o AI Assistant atua apenas em tabelas comuns de `public` e não executa DDL delegado de `storage`/`auth`/`realtime` (use o SQL Editor). |
| `HTTP 503: Delegação de políticas do Storage indisponível` | Projects API (`503`) | Senha em `META_ADMIN_DSN` ausente ou inválida ao derivar a chave HMAC de delegação do tenant. | Verifique `META_ADMIN_DSN` / `META_ADMIN_DB_PASSWORD` e reexecute as migrations do control plane. |

---

## 6. Referências de Implementação

- Roles por tenant, ownership, publications e grants de schema: [tenant_meta_role.sql](../../../servidor/api-internal/app/tenant_meta_role.sql)
- Guarda SQL de delegação Storage/Auth/Realtime e event trigger `studio_guard_system_trigger_security`: [studio_storage_policies.sql](../../../servidor/api-internal/app/studio_storage_policies.sql)
- Validador AST do Studio SQL, reescritor de DDL delegado e pinning do S3 Vectors FDW: [storage_policies.py](../../../servidor/api-internal/app/storage_policies.py)
- Guarda do S3 Vectors FDW e event trigger `studio_vector_fdw_enforce_server_endpoint`: [studio_vector_fdw_guard.sql](../../../servidor/api-internal/app/studio_vector_fdw_guard.sql)
- Proxy de consulta do Postgres-Meta (`POST /api/projects/{ref}/meta/query`): [project_insights.py](../../../servidor/api-internal/app/routers/project_insights.py)
- Roles por tenant de Auth e PostgREST (`tenant_auth_*`, `tenant_rest_*`): [tenant_service_roles.sh](../../../servidor/generateProject/lib/tenant_service_roles.sh)
- Role de telemetria (`platform_reader`): [tenant_reader_role.sh](../../../servidor/generateProject/lib/tenant_reader_role.sh) e [control_plane_roles.py](../../../servidor/api-internal/app/control_plane_roles.py)
- Extensões do template (`pgvector`, `wrappers`), `meta_trap`, `meta_guest` e `meta_guard`: [create_template.sh](../../../servidor/volumes/db/create_template.sh)
- Modelo de privilégios de `pg_net` (`net`) e `supabase_functions`: [webhooks.sql](../../../servidor/volumes/db/webhooks.sql)
- Regras AST e mapeamento de erros do AI Assistant SQL: [assistant_sql.py](../../../servidor/api-internal/app/assistant_sql.py) e [assistant_sql_errors.py](../../../servidor/api-internal/app/assistant_sql_errors.py)
