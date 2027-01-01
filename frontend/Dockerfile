# Dev image for the Vite dev server. Code is bind-mounted at /app by docker compose;
# node_modules stays inside the container (an anonymous volume), never the Windows copy.
FROM node:24-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8

# 9F: Debian security updates (the weekly image scan found fixed CVEs in the base image)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

# Optional extra CA certificates from infrastructure/certs (see its README). Node uses its own
# root list, so we build one bundle: Node's roots + any extra *.crt files.
COPY --from=certs . /tmp/extra-certs/
RUN node -p "require('tls').rootCertificates.join('\n')" > /etc/node-ca-bundle.pem \
 && for f in /tmp/extra-certs/*.crt; do if [ -f "$f" ]; then cat "$f" >> /etc/node-ca-bundle.pem; fi; done
ENV NODE_EXTRA_CA_CERTS=/etc/node-ca-bundle.pem

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
