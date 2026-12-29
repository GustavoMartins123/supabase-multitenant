FROM python:3.12.16-slim
COPY --from=ghcr.io/gustavomartins123/multitenant-edge-runtime:v1.79.5-wsfix /usr/local/bin/edge-runtime /usr/local/bin/edge-runtime
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY policy.py server.py ./
USER 65532:65532
EXPOSE 18030
CMD ["python3", "-u", "/app/server.py"]
