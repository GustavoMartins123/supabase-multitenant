# Compatibility matrix

Which upstream versions each release of `supabase-multitenant` is built and
tested against. One row per moving part; the platform row is the canonical
`VERSION` at the repository root and is enforced by
`tools/check-version-parity.py`.

> This project is an **unofficial** self-hosted distribution. It is not
> affiliated with, sponsored by, or endorsed by Supabase. Version pins here
> describe what this repository builds, not what upstream supports.

## Current release

| Component | Pinned version | Where the pin lives |
| --- | --- | --- |
| **Plataforma** | `0.13.0-alpha` | `VERSION` |
| Projects API (runtime) | `0.13.0-alpha` | `servidor/api-internal/app/version.py` |
| OpenAPI document | `0.13.0-alpha` | `docs/api/openapi.json` (`info.version`) |
| Dart client | `0.13.0-alpha` | `studio/projects_api_client/pubspec.yaml` |
| Studio app (Flutter) | `0.13.0-alpha+1` | `studio/seletor_de_projetos/pubspec.yaml` |

## Upstream Supabase components

| Component | Pinned version | Where the pin lives | Patched here |
| --- | --- | --- | --- |
| Supabase Studio | commit `20290c71bdc48bef1720bfe7d292f3b9e6154f7d` (`multitenant-studio:20290c7-context-v21`, `next@16.4.6`, `sharp@0.35.5`, `node:22.24.0-trixie-slim`, non-root `node`) | `studio/docker-compose.yml`, `studio/studio-slug/Dockerfile` | yes — `studio-project-context.patch`, `studio-edge-functions.patch`, `studio-security-deps.patch` |
| Postgres (projects) | `supabase/postgres:17.12.0.006` | `servidor/volumes/db/Dockerfile` | no |
| Realtime | `v2.190.9` (`supabase/realtime:v2.190.9` + patched `.beam`s) | `servidor/volumes/realtime/Dockerfile` (`REALTIME_VER`) | yes — 3 `.ex` |
| Storage API | `supabase/storage-api:v1.109.0` | `servidor/.env.example` (`STORAGE_IMAGE`) | no — official image, unpatched by design |
| imgproxy | `darthsim/imgproxy:v4.0.27` | `servidor/.env.example` (`IMGPROXY_IMAGE`) | no |
| Supavisor | `supabase/supavisor:2.10.4` | `servidor/docker-compose.yml` | no |
| Edge Runtime | `ghcr.io/gustavomartins123/multitenant-edge-runtime:v1.79.5-wsfix` | `servidor/docker-compose.yml` | yes — `GustavoMartins123/supabase-edge-runtime-custom@v1.79.5-wsfix` |
| Postgres-Meta | `supabase/postgres-meta:v1.1.1` | `servidor/docker-compose-api.yml` | yes — internal auth wrapper |
| Logflare / Analytics | `v1.50.15` | `servidor/volumes/analytics/Dockerfile` (`LOGFLARE_VER`) | yes — 2 `.ex` + 1 `.exs` |

## Infrastructure components

| Component | Pinned version | Where the pin lives |
| --- | --- | --- |
| Traefik | `traefik:v3.8.2` | `servidor/traefik/docker-compose.yml` |
| Vector | `timberio/vector:0.63.0-alpine` | `servidor/docker-compose.yml` |
| OpenResty (Studio gateway) | `openresty/openresty:1.31.9.1-noble` | `studio/Dockerfile` |
| Nginx (data-plane proxy) | `nginx/nginx-unprivileged:1.31.11-alpine3.24-slim` | `servidor/.env.example` (`STORAGE_DATA_PLANE_PROXY_IMAGE`), `servidor/traefik/docker-compose.yml` |
| Authelia | `authelia/authelia:4.39.28` | `studio/docker-compose.yml` |
| Redis (Authelia sessions & traffic) | `redis:8.8.6-alpine3.23` | `studio/docker-compose.yml`, `servidor/docker-compose-api.yml` |
| Studio assistant | `node:22.24.0-trixie-slim`, AI SDK 6, local SQLite | `studio/assistant/Dockerfile` |
| Python (API image) | `python:3.12.16-slim` | `servidor/api-internal/Dockerfile` |
| Realtime runtime | `supabase/realtime:v2.190.9` (official release image) | `servidor/volumes/realtime/Dockerfile` |
| Elixir / OTP (Analytics) | `1.19.7` / `27.3.4.21` on `trixie-20261123-slim` | `servidor/volumes/analytics/Dockerfile` |

## Toolchain used to produce release artifacts

| Tool | Version | Used for |
| --- | --- | --- |
| Python | `3.12` | API, host-agent, `tools/`, CI |
| Flutter / Dart SDK | `stable`, Dart `>=3.4.0 <4.0.0` | `studio/seletor_de_projetos` |
| openapi-generator | `7.12.0` | `tools/generate_dart_client.sh` |
| gitleaks | `8.28.0` | secret scanning in CI |
| Lua | `5.4` (`luac -p`) | OpenResty syntax gate |

## Patched upstream surface

A patched file is a rebase liability: bumping the upstream version above can
silently drop or conflict with these. Any bump must re-apply and re-test them.

| File | Upstream project | Overwrites | Guard at build |
| --- | --- | --- | --- |
| `studio/studio-slug/studio-project-context.patch` | Supabase Studio | applied as a diff | `git apply --check` (`studio-slug/Dockerfile:34`) |
| `servidor/volumes/analytics/dialect_translation.ex` | Logflare | `lib/logflare/sql/dialect_translation.ex` | behavioral smoke (`analytics/Dockerfile:46`) |
| `servidor/volumes/analytics/sql.ex` | Logflare | `lib/logflare/sql.ex` | behavioral smoke (`analytics/Dockerfile:46`) |
| `servidor/volumes/analytics/translation_smoke.exs` | — (own script) | nothing; copied to `/tmp` | it *is* the smoke |
| `servidor/volumes/realtime/replication_connection.ex` | Realtime | `lib/realtime/tenants/replication_connection.ex` (compiled `.beam` overlay on `supabase/realtime:v2.190.9`) | `Code.compile_file` only (`realtime/Dockerfile:21`) |
| `servidor/volumes/realtime/metrics_controller.ex` | Realtime | `lib/realtime_web/controllers/metrics_controller.ex` (compiled `.beam` overlay on `supabase/realtime:v2.190.9`) | `Code.compile_file` only (`realtime/Dockerfile:21`) |
| `servidor/volumes/realtime/router.ex` | Realtime | `lib/realtime_web/router.ex` (compiled `.beam` overlay on `supabase/realtime:v2.190.9`) | `Code.compile_file` only (`realtime/Dockerfile:21`) |
| `servidor/volumes/realtime/tenant_controller_test.exs` | Realtime | not copied into image (reference test only) | **none — not built or executed in image build** |

The three guard levels are not equivalent, and the difference decides how risky
a bump of each component is.

`git apply --check` and the Logflare smoke (`RUN mix run --no-start
/tmp/analytics_translation_smoke.exs`) both **fail the build** when upstream
moves under the patch. Studio and Logflare are therefore safe to bump in the
sense that a broken bump cannot produce a silently wrong image.

The three Realtime `.ex` files are full-file module replacements compiled via
`Code.compile_file` against the official `supabase/realtime:v2.190.9` release
runtime (`servidor/volumes/realtime/Dockerfile`) and overlaid into
`/app/lib/realtime-2.190.9/ebin/`. Compilation catches syntax errors or missing
macros/structs at build time, but **not** the failure that actually matters:
upstream fixing a bug inside one of these modules, and the replacement silently
reverting the fix. A Realtime bump must be reviewed by diffing upstream's
version of each replaced path between the old and new ref — the build will not
do it for you.

`tenant_controller_test.exs` remains in the repository as a reference file and
is not copied into or executed during the `supabase/realtime:v2.190.9` image
build, so it currently guards nothing.

## Update procedure

1. Change `VERSION` at the root.
2. Change `servidor/api-internal/app/version.py` to match.
3. Run `python tools/export_openapi.py` to regenerate `docs/api/openapi.json`.
4. Run `python tools/check-version-parity.py --fix` to propagate to the Dart
   client, the Flutter pubspec, the generator script, and this file.
5. Run `python tools/check-version-parity.py` (no flag) to confirm it is clean.
6. Update this matrix's upstream rows if any pin moved.
7. Follow [docs/operations/upgrades.md](docs/operations/upgrades.md) to roll out.
