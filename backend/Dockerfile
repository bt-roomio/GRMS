# syntax=docker/dockerfile:1

# AsyncAPI UI bundle for /api/v1/asyncapi/ (shuttle/views/asyncapi.py, keep UI_VERSION in step):
# the npm tarball pinned by checksum, so the page needs no CDN.
FROM busybox:1.37 AS asyncapi-ui
ADD --checksum=sha256:75da5a1ea90d664742941a71369d69ce0d0dcbaa40b36b2d944aeed977d77da6 \
  https://registry.npmjs.org/@asyncapi/react-component/-/react-component-3.2.3.tgz /tmp/ui.tgz
RUN mkdir -p /out && tar -xzf /tmp/ui.tgz -C /tmp && \
  cp /tmp/package/browser/standalone/index.js /tmp/package/browser/standalone/index.js.LICENSE.txt \
     /tmp/package/styles/default.min.css /tmp/package/LICENSE /out/

# uv and Python pinned together. Astral publishes versioned images for Debian 13 (trixie) only:
# the floating bookworm tags stopped updating at uv 0.9.30 / Python 3.13.11 (February 2026).
FROM ghcr.io/astral-sh/uv:0.13.14-python3.13-trixie-slim

ENV UV_COMPILE_BYTECODE=1 \
  UV_LINK_MODE=copy \
  PYTHONUNBUFFERED=1 \
  PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# docker CLI + compose (static builds): celery-low brings up tenant Node-RED instances via docker.sock.
# 28, not 29: CLI 29 requires Engine API >= 1.44 on the host.
COPY --from=docker:28-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:28-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose

# Dependencies in a separate layer, invalidated only when the lock file changes
RUN --mount=type=cache,target=/root/.cache/uv \
  --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
  --mount=type=bind,source=uv.lock,target=uv.lock \
  uv sync --frozen --no-dev --no-install-project

COPY . .
COPY --from=asyncapi-ui /out/ apps/shuttle/static/asyncapi/react-component-3.2.3/

# Install the project + create the user + permissions
RUN --mount=type=cache,target=/root/.cache/uv \
  uv sync --frozen --no-dev && \
  mkdir -p /prom_mp && \
  chmod +x /app/entrypoint.sh

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

CMD ["/app/entrypoint.sh"]
