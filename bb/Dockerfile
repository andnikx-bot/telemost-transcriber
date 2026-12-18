# bb: сервер getbb.app со встроенным агентом bb harness — по треду на каждый созвон.
# Запускается bb-server без демона машины: у агента нет shell и файлов, только модель (и поиск в интернете).
# Модель подключается входом в аккаунт: `docker compose exec bb bb-sign-in` (или веб-интерфейс bb:
# Settings → Plugins → bb harness → Model sign-ins).
ARG NODE_IMAGE=node:22-bookworm-slim

FROM ${NODE_IMAGE} AS build
# компилятор — на случай, если для нативных модулей (better-sqlite3, node-pty) нет готовой сборки
RUN apt-get update && apt-get install -y --no-install-recommends python3 make g++ ca-certificates \
 && rm -rf /var/lib/apt/lists/*
ARG BB_VERSION=0.52.0
RUN npm install --prefix /opt/bb --omit=dev --no-audit --no-fund "bb-app@${BB_VERSION}" \
 && npm cache clean --force

FROM ${NODE_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates tini \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /data && chown node:node /data
COPY --from=build /opt/bb /opt/bb
COPY --chmod=755 entrypoint.sh /usr/local/bin/bb-entrypoint
COPY --chmod=755 sign-in.js /usr/local/bin/bb-sign-in
COPY setup.mjs /opt/bb-setup.mjs
ENV PATH=/opt/bb/node_modules/.bin:$PATH \
    BB_DATA_DIR=/data \
    BB_SERVER_URL=http://127.0.0.1:38886 \
    BB_TELEMETRY=false
USER node
VOLUME /data
EXPOSE 38886
HEALTHCHECK --interval=15s --timeout=5s --start-period=90s --retries=5 \
  CMD node -e "fetch('http://127.0.0.1:38886/health').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"
ENTRYPOINT ["tini", "-g", "--", "bb-entrypoint"]
