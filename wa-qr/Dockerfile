FROM node:22-alpine

WORKDIR /app

ENV NODE_ENV=production

COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

COPY src ./src

# Carpeta de sesiones del volumen, del usuario no root de la imagen.
RUN mkdir -p /data && chown node:node /data

USER node

EXPOSE 8090

CMD ["node", "src/server.mjs"]
