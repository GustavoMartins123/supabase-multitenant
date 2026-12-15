ARG REALTIME_VER=v2.190.9
ARG REALTIME_VERSION=2.190.9
FROM supabase/realtime:${REALTIME_VER} AS builder
USER root

COPY volumes/realtime/replication_connection.ex /tmp/patches/replication_connection.ex
COPY volumes/realtime/metrics_controller.ex /tmp/patches/metrics_controller.ex
COPY volumes/realtime/router.ex /tmp/patches/router.ex

# Compile the multitenant adaptations against the exact upstream runtime libraries.
# These values only satisfy the release config reader during compilation.
RUN APP_NAME=realtime DB_IP_VERSION=ipv4 \
    API_JWT_SECRET=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
    METRICS_JWT_SECRET=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
    SECRET_KEY_BASE=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
    DB_ENC_KEY=0000000000000000 \
    /app/bin/realtime eval ' \
      Code.compiler_options(ignore_module_conflict: true); \
      File.mkdir_p!("/tmp/patched-beams"); \
      for path <- ["/tmp/patches/replication_connection.ex", "/tmp/patches/metrics_controller.ex", "/tmp/patches/router.ex"], \
          {module, binary} <- Code.compile_file(path) do \
        File.write!(Path.join("/tmp/patched-beams", Atom.to_string(module) <> ".beam"), binary) \
      end'

FROM supabase/realtime:${REALTIME_VER}
ARG REALTIME_VERSION=2.190.9
COPY --from=builder --chown=nobody:root /tmp/patched-beams/ /app/lib/realtime-${REALTIME_VERSION}/ebin/
