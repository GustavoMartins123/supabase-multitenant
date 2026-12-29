FROM python:3.12.16-slim
ARG STORAGE_RUN_AS_USER=1000:1000
WORKDIR /docker
COPY ./api-internal/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /var/lib/projects-api \
    && chown "${STORAGE_RUN_AS_USER}" /var/lib/projects-api \
    && chmod 0700 /var/lib/projects-api
COPY ./api-internal/app ./app
EXPOSE 18000
CMD ["uvicorn", "app.asgi:app", "--host", "0.0.0.0", "--port", "18000", "--proxy-headers"]
