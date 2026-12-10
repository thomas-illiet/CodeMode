# syntax=docker/dockerfile:1.7

ARG UV_IMAGE="ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f"
ARG BUILD_IMAGE="registry.access.redhat.com/ubi9/python-312@sha256:5a0471c98fc10017d011c16b7615cd1d7f157d796f89eb4900ca0dc6c87384cf"
ARG RUNTIME_IMAGE="registry.access.redhat.com/ubi9/python-312-minimal@sha256:3c3413652c3cf6aab00587926949ca8884f06b7d28dbbe69508e29aade34e2fe"
ARG NODE_IMAGE="docker.io/library/node:24-alpine@sha256:c20202e30389495313c0525dea9595a486ff2b09dda6bdf40bf95706e2498a54"

FROM ${UV_IMAGE} AS uv

FROM ${BUILD_IMAGE} AS builder

USER 0
WORKDIR /build

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-default-groups --no-editable \
    && chmod -R a+rX /opt/venv

FROM builder AS portal-schema
RUN /opt/venv/bin/python -m code_mode_gateway.portal.openapi > /build/openapi.json

FROM ${NODE_IMAGE} AS portal-web
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
COPY --from=portal-schema /build/openapi.json ./
RUN npm run generate:api && npm run build

FROM ${RUNTIME_IMAGE} AS runtime

USER 0
WORKDIR /app

COPY --from=builder --chown=0:0 /opt/venv /opt/venv
COPY --chown=0:0 config/demo.yaml config/managed-demo.yaml ./config/
RUN chmod 0755 /app/config && chmod 0644 /app/config/*.yaml \
    && install -d -m 0770 -o 10001 -g 0 /demo-upstream-client-tls \
    && install -m 0640 -o 10001 -g 0 /dev/null /demo-upstream-client-tls/.init

ENV PATH="/opt/venv/bin:${PATH}" \
    CODEMODE_MANIFEST=/app/config/demo.yaml \
    CODEMODE_PORT=8080 \
    HOME=/tmp/home \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TMPDIR=/tmp \
    XDG_CACHE_HOME=/tmp/cache \
    XDG_CONFIG_HOME=/tmp/config

EXPOSE 8080

USER 1001

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health/live', timeout=2).read()"]

FROM runtime AS portal
COPY --from=portal-web --chown=0:0 /build/dist /app/frontend
ENV PORTAL_FRONTEND_DIR=/app/frontend
CMD ["codemode-portal"]

FROM runtime AS worker
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=5 \
    CMD ["python", "-c", "import urllib.request; body = urllib.request.urlopen('http://127.0.0.1:9090/metrics', timeout=2).read(); assert b'codemode_usage_worker_ready 1.0' in body"]
CMD ["codemode-worker"]

FROM runtime AS mcp
USER 0
COPY --chown=0:0 alembic.ini ./
COPY --chown=0:0 migrations ./migrations
RUN install -d -o 10001 -g 0 /demo-server-tls /demo-client-tls \
    && install -o 10001 -g 0 /dev/null /demo-server-tls/.init \
    && install -o 10001 -g 0 /dev/null /demo-client-tls/.init \
    && install -d -m 0770 -o 10001 -g 0 /demo-upstream-server-tls \
    && install -m 0640 -o 10001 -g 0 /dev/null /demo-upstream-server-tls/.init
USER 1001
CMD ["codemode-mcp"]
