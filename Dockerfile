# Builds the ptrainer-mcp-http image: app + Litestream, run via
# docker-entrypoint.sh. See DEPLOYMENT.md for how this gets deployed to Fly.io.
#
# Pattern follows Astral's official multi-stage uv guide:
# https://docs.astral.sh/uv/guides/integration/docker/
FROM ghcr.io/astral-sh/uv:python3.12-trixie-slim AS builder

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1 UV_PYTHON_DOWNLOADS=0

WORKDIR /app

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project

COPY . /app

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked

FROM python:3.12-slim-trixie

# Pinned Litestream binary — verified path from the official image's Dockerfile:
# https://github.com/benbjohnson/litestream/blob/main/Dockerfile
COPY --from=litestream/litestream:0.5.13 /usr/local/bin/litestream /usr/local/bin/litestream

RUN groupadd --system --gid 999 nonroot \
    && useradd --system --gid 999 --uid 999 --create-home nonroot \
    && mkdir -p /data && chown nonroot:nonroot /data

COPY --from=builder --chown=nonroot:nonroot /app /app
COPY --chown=nonroot:nonroot litestream.yml /etc/litestream.yml
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PTRAINER_DB=/data/ptrainer.db \
    PORT=8080

USER nonroot
WORKDIR /app

EXPOSE 8080

ENTRYPOINT ["docker-entrypoint.sh"]
