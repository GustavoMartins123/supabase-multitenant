FROM mcr.microsoft.com/playwright/python:v1.66.0-noble
RUN apt-get update && apt-get install -y --no-install-recommends libnss3-tools \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir playwright==1.66.0
ENTRYPOINT ["python"]
