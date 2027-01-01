# Dev image for the API and the Celery worker. Code is bind-mounted at /app by docker compose;
# the virtualenv lives in /opt/venv so the mount does not hide it.
FROM python:3.13.18-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /bin/

# Optional extra CA certificates from infrastructure/certs (see its README). Empty folder = no change.
COPY --from=certs . /usr/local/share/ca-certificates/extra/
RUN update-ca-certificates

# Tesseract OCR with English (SPEC C6): reads scanned PDF pages in the Celery worker.
# 9F: Debian security updates first (the weekly image scan found fixed CVEs in the base image).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_SYSTEM_CERTS=true \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project

COPY . .

EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
