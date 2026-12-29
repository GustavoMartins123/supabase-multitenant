FROM golang:1.25.1 AS builder

WORKDIR /src
COPY go.mod ./
COPY cmd ./cmd
COPY internal ./internal

RUN mkdir -p /out/run/guard /out/var/lib/guard \
    && chmod 0750 /out/run/guard \
    && chmod 0700 /out/var/lib/guard \
    && chown 65532:65532 /out/run/guard /out/var/lib/guard

RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/guardd ./cmd/guardd

FROM scratch

COPY --from=builder /out/guardd /guardd
COPY --from=builder --chown=65532:65532 /out/run/guard /run/guard
COPY --from=builder --chown=65532:65532 /out/var/lib/guard /var/lib/guard

USER 65532:65532
ENTRYPOINT ["/guardd"]
