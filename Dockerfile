# syntax=docker/dockerfile:1
# SchronAlert – production image for Cloud Run.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080 \
    SCHRONALERT_ENV=production

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY schronalert ./schronalert
COPY main.py .

# Run as an unprivileged user; writable dir only for the local SQLite fallback.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/.data && chown -R appuser:appuser /app/.data
USER appuser

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/healthz')" || exit 1

# No secrets are baked into the image: credentials come from the Cloud Run
# service account (Vertex AI) or Secret Manager-backed env vars at runtime.
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT}"]
