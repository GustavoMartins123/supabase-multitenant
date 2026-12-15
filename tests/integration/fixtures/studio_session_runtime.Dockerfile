FROM python:3.12.16-slim
RUN apt-get update && apt-get install -y --no-install-recommends openssl \
    && rm -rf /var/lib/apt/lists/*
ENTRYPOINT ["python"]
