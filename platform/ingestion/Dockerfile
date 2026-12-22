FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY ingestion/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY common /app/common
COPY ingestion/app /app/app
COPY warehouse /app/warehouse
COPY config /app/config
COPY tests /app/tests
COPY docs /app/docs
COPY scripts /app/scripts
COPY README.md /app/README.md

RUN mkdir -p /app/artifacts

CMD ["python", "-m", "app.runner"]
