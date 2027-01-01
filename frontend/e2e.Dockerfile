# Browser tests (Playwright) for the docker compose "e2e" profile. The official image has
# Chromium and WebKit with their system libraries. Keep its version equal to
# @playwright/test in package-lock.json.
FROM mcr.microsoft.com/playwright:v1.66.1-noble

# Optional extra CA certificates from infrastructure/certs (see its README), as in the web image.
COPY --from=certs . /tmp/extra-certs/
RUN node -p "require('tls').rootCertificates.join('\n')" > /etc/node-ca-bundle.pem \
 && for f in /tmp/extra-certs/*.crt; do if [ -f "$f" ]; then cat "$f" >> /etc/node-ca-bundle.pem; fi; done
ENV NODE_EXTRA_CA_CERTS=/etc/node-ca-bundle.pem

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
CMD ["npx", "playwright", "test"]
