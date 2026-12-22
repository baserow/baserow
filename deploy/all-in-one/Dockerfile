# syntax=docker/dockerfile:1
ARG BACKEND_IMAGE=baserow/backend
ARG CADDY_VERSION=2.11.7
FROM --platform=$BUILDPLATFORM node:24.22.1-trixie-slim AS frontend
WORKDIR /baserow/web-frontend
ENV NUXT_TELEMETRY_DISABLED=1
COPY web-frontend/package.json web-frontend/yarn.lock ./
RUN --mount=type=cache,target=/usr/local/share/.cache/yarn yarn install --frozen-lockfile
COPY web-frontend ./
COPY premium/web-frontend ../premium/web-frontend
COPY enterprise/web-frontend ../enterprise/web-frontend
RUN ln -s /baserow/web-frontend/node_modules ../premium/web-frontend/node_modules && \
    ln -s /baserow/web-frontend/node_modules ../enterprise/web-frontend/node_modules && \
    BASEROW_STATIC_BUILD=1 NODE_OPTIONS=--max-old-space-size=8192 yarn nuxt generate --dotenv /dev/null

FROM caddy:${CADDY_VERSION} AS caddy_image
FROM python:3.14.8-slim-trixie AS supervisor
RUN pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes --target=/opt/supervisor \
    -r /dev/stdin <<'REQUIREMENTS'
supervisor==4.3.0 --hash=sha256:0bcb763fddafba410f35cbde226aa7f8514b9fb82eb05a0c85f6588d1c13f8db
REQUIREMENTS

# hadolint ignore=DL3006
FROM ${BACKEND_IMAGE} AS base
USER root
WORKDIR /
ENV DATA_DIR=/baserow/data \
    BASEROW_IMAGE_TYPE=all-in-one \
    BASEROW_DISABLE_PLUGIN_INSTALL_ON_STARTUP=yes \
    BASEROW_CADDY_FRONTEND_HANDLER=/baserow/caddy/static.caddy \
    POSTGRES_LOCATION=/etc/postgresql/15/main

RUN apt-get update && apt-get install -y --no-install-recommends psmisc gawk tzdata-legacy && \
    apt-get clean && rm -rf /var/lib/apt/lists/* && \
    mkdir -p /var/log/supervisor /baserow/data && chown "$DOCKER_USER:" /baserow/data
COPY --from=supervisor /opt/supervisor/supervisor /usr/local/lib/python3.14/site-packages/supervisor
COPY --from=caddy_image /usr/bin/caddy /usr/bin/caddy
COPY --from=frontend /baserow/web-frontend/.output/public/ /baserow/frontend/
COPY --from=frontend /baserow/web-frontend/.output/frontend-config.json /baserow/frontend-config.json
COPY Caddyfile deploy/all-in-one/static.caddy /baserow/caddy/
COPY deploy/all-in-one/supervisor/ /baserow/supervisor/
COPY deploy/all-in-one/baserow.sh /baserow.sh
HEALTHCHECK --start-period=10m --interval=60s CMD ["/baserow/backend/docker/docker-entrypoint.sh", "backend-healthcheck"]
ENTRYPOINT ["/baserow.sh"]
CMD ["start"]
EXPOSE 80 25

FROM base AS prod-lite
ENV DISABLE_EMBEDDED_PSQL=yes DISABLE_EMBEDDED_REDIS=yes

FROM base AS prod
# Install postgres + redis (PGDG repo already added in base stage)
RUN curl -fsSL https://packages.redis.io/keys/deb -o /usr/share/keyrings/redis-archive-keyring.asc && \
    echo "deb [signed-by=/usr/share/keyrings/redis-archive-keyring.asc] https://packages.redis.io/deb trixie main" > /etc/apt/sources.list.d/redis.list && \
    apt-get update && \
    apt-get install --no-install-recommends -y \
    "postgresql-${POSTGRES_VERSION}" \
    "postgresql-${POSTGRES_VERSION}-pgvector" \
    redis \
    && apt-get clean && rm -rf /var/lib/apt/lists/* \
    && \
    # Setup redis
    usermod -a -G tty redis && \
    sed -i 's/daemonize yes/daemonize no/g' /etc/redis/redis.conf && \
    sed -i 's/daemonize no/daemonize no\nbind 127.0.0.1/g' /etc/redis/redis.conf && \
    sed -i '/^logfile/d' /etc/redis/redis.conf && \
    chown redis:redis /etc/redis/redis.conf
