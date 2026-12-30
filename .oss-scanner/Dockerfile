# Image for Anthropic's OSS Scanner (https://github.com/anthropics/oss-scanner), which
# builds this file with the repository root as context and then audits /src offline.
#
# It starts from the published all-in-one image because the scanner runs a single
# `docker build`, so it can't build the backend and web-frontend images that
# deploy/all-in-one/Dockerfile needs first. Only the system packages (PostgreSQL, Redis,
# Caddy, Node.js, wasmtime, mox) come from that image. All Baserow code, startup scripts
# and dependencies are replaced with the ones from the checkout.
#
# develop-latest is built from the last commit on develop, so the system packages match the
# checkout. It only exists for amd64, which is what the scanner uses. On an ARM machine,
# build with `--build-arg BASE_IMAGE=baserow/baserow:latest`.
ARG BASE_IMAGE=baserow/baserow:develop-latest
# hadolint ignore=DL3006
FROM ${BASE_IMAGE}

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Fixed credentials, so that a shell opened later can use the database and the API without
# reading generated secrets. Nothing outside the scanner uses this image.
ENV DISABLE_VOLUME_CHECK=yes \
    DATABASE_PASSWORD=baserow \
    REDIS_PASSWORD=baserow \
    SECRET_KEY=oss-scanner-secret-key \
    BASEROW_JWT_SIGNING_KEY=oss-scanner-jwt-signing-key \
    BASEROW_PUBLIC_URL=http://localhost \
    BASEROW_AMOUNT_OF_GUNICORN_WORKERS=1 \
    BASEROW_AMOUNT_OF_WORKERS=1 \
    BASEROW_RUN_MINIMAL=yes \
    SYNC_TEMPLATES_ON_STARTUP=false \
    BASEROW_ENTERPRISE_CODE_RUNNER_WASMTIME_EXECUTABLE=/usr/local/bin/wasmtime \
    BASEROW_ENTERPRISE_CODE_RUNNER_QUICKJS_WASM_PATH=/usr/local/lib/baserow/qjs.wasm

# The base image has its own /etc/mime.types. Without keeping it here, the scanner's own
# package installation stops at a prompt about that file.
RUN apt-get update \
    && apt-get install -y --no-install-recommends -o Dpkg::Options::=--force-confold \
        git media-types procps \
    && rm -rf /var/lib/apt/lists/* \
    # The checkout belongs to the Baserow user, while the scanner works as root.
    && git config --system --add safe.directory /src

# hadolint ignore=DL3022
COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /uvx /usr/local/bin/

COPY --chown=9999:9999 . /src

# The startup scripts expect the code in /baserow. Link it to the checkout, so that an edit
# in /src applies to the running app and the tests. The supervisor directory is a copy
# because the startup script moves files around in it.
RUN rm -rf /baserow/{backend,premium,enterprise,web-frontend,supervisor,plugins} \
    && ln -s /src/{backend,premium,enterprise,web-frontend,tests,docs} /baserow/ \
    && cp -a /src/deploy/all-in-one/supervisor /baserow/supervisor \
    && cp -a /src/deploy/all-in-one/baserow.sh /baserow.sh \
    && cp -a /src/Caddyfile /baserow/caddy/Caddyfile \
    && cp /src/backend/docker/mime.types /etc/mime.types \
    && install -d -o 9999 -g 9999 /baserow/plugins \
    && cp -a /src/deploy/plugins/*.sh /baserow/plugins/ \
    && ln -s /src/.oss-scanner/baserow-scan /usr/local/bin/baserow-scan

WORKDIR /src/backend
RUN su-exec 9999:9999 uv sync --frozen \
    && rm -rf /tmp/baserow_uv_cache

WORKDIR /src/web-frontend
RUN export HOME=/baserow YARN_CACHE_FOLDER=/tmp/yarn-cache NUXT_TELEMETRY_DISABLED=1 \
    && NODE_ENV=development su-exec 9999:9999 yarn install --pure-lockfile \
    && NODE_ENV=production su-exec 9999:9999 yarn build \
    && rm -rf /tmp/yarn-cache

# Create and migrate the database now, so that the app starts quickly during the audit.
# CREATEDB lets the test suite create its own database. Only a superuser can create the
# vector extension, so add it to the template that the test database is copied from.
WORKDIR /
RUN pg_ctlcluster "$POSTGRES_VERSION" main start \
    && su postgres -c "psql -d template1 -c 'CREATE EXTENSION vector'" \
    && pg_ctlcluster "$POSTGRES_VERSION" main stop -m fast \
    && /baserow.sh backend-cmd-with-db manage migrate \
    && baserow-scan db \
    && su postgres -c "psql -c 'ALTER USER baserow CREATEDB'" \
    && pg_ctlcluster "$POSTGRES_VERSION" main stop -m fast

# Prove that the image works, without failing the build on a failing test.
RUN (baserow-scan pytest -q tests/baserow/api/users \
        || echo "WARNING: the backend smoke test failed") \
    && pg_ctlcluster "$POSTGRES_VERSION" main stop -m fast

WORKDIR /src
ENTRYPOINT []
CMD ["bash"]
