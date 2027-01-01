# The public demo in one image: the web app, Caddy and the API (docs/RUNBOOK.md, "Free
# hosting"). Build from the repo root:
#   docker build -f infrastructure/deployment/render/Dockerfile -t askdesk-demo .

FROM node:24-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS web
COPY infrastructure/certs/ /tmp/extra-certs/
RUN node -p "require('tls').rootCertificates.join('\n')" > /etc/node-ca-bundle.pem \
 && for f in /tmp/extra-certs/*.crt; do if [ -f "$f" ]; then cat "$f" >> /etc/node-ca-bundle.pem; fi; done
ENV NODE_EXTRA_CA_CERTS=/etc/node-ca-bundle.pem
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
# the home page offers the demo: this server has no accounts
ENV VITE_PUBLIC_DEMO=true
RUN npm run build

FROM python:3.13.18-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS python
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/
COPY infrastructure/certs/ /usr/local/share/ca-certificates/extra/
RUN update-ca-certificates
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_SYSTEM_CERTS=true \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS caddy

FROM python:3.13.18-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip \
    && useradd --system --uid 10001 --user-group --home-dir /app --no-create-home askdesk \
    && mkdir -p /data/uploads \
    && chown askdesk:askdesk /data/uploads
COPY --from=python /opt/venv /opt/venv
# cat, not cp: the original file may bind low ports, which this container is not allowed to do
COPY --from=caddy /usr/bin/caddy /tmp/caddy
RUN cat /tmp/caddy > /usr/local/bin/caddy && chmod 755 /usr/local/bin/caddy && rm /tmp/caddy
COPY --from=web /app/dist /srv
COPY infrastructure/deployment/render/Caddyfile infrastructure/deployment/caddy/caddy-headers.snippet /etc/caddy/
COPY infrastructure/deployment/render/start.sh /usr/local/bin/askdesk-start
WORKDIR /app
COPY backend/alembic.ini ./
COPY database/migrations/ /database/migrations/
COPY database/seeds/demo_docs/ /demo_docs/
COPY backend/app ./app
# Compiled ahead of time: a free server has little CPU, and it starts again after every sleep
# (the base image ships Python's own library uncompiled).
RUN python -m compileall -q -x 'test|idlelib|lib2to3' /usr/local/lib/python3.13 \
    && python -m compileall -q app /database/migrations \
    && chmod 755 /usr/local/bin/askdesk-start
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=2 \
    XDG_DATA_HOME=/tmp \
    XDG_CONFIG_HOME=/tmp \
    STORAGE_DIR=/data/uploads \
    DEMO_DOCS_DIR=/demo_docs
USER askdesk
EXPOSE 10000
CMD ["askdesk-start"]
