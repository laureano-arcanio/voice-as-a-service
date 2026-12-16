# Sidecar de WhatsApp por QR (Baileys, librería no oficial): versión exacta de la base fijada por digest
# y dependencias por package-lock con npm ci (docs/features/WHATSAPP_QR.md).
FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498

WORKDIR /app

ENV NODE_ENV=production

COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

COPY src ./src

# Sin /data: las sesiones se cifran en Postgres (wa_qr_auth) y el contenedor corre con read_only.
USER node

EXPOSE 8090

CMD ["node", "src/server.mjs"]
