# roomio GRMS — Backend

## Building the Docker image

Run all commands from the `backend/` directory.

### Preparation (once)

```bash
make buildx-setup
```

### Local build (no push)

```bash
make build              # current platform, tag :dev
make build TAG=feature  # custom tag
```

### Push to the GitLab Registry

```bash
make push-dev           # multi-platform → registry:dev
make push-prod          # multi-platform → registry:latest
make push TAG=my-tag    # custom tag
```

Registry: `registry.gitlab.com/yroomio/grms`
Platforms: `linux/amd64`, `linux/arm64`

---

## Image layout

- Base image: `ghcr.io/astral-sh/uv:0.13.14-python3.13-trixie-slim`
- Package manager: `uv` (two layers: dependencies are separate from the code)
- Venv: `/app/.venv`
- Working directory: `/app`
- User: `app` (non-root, home `/home/app`)
- Entry point: `/app/entrypoint.sh`

The entrypoint runs:
1. `manage.py migrate`
2. `manage.py collectstatic`
3. Start of `gunicorn` with Uvicorn workers (ASGI)

---

## Debugging the image

```bash
# Open a shell in a container from the registry
docker run --rm -it registry.gitlab.com/yroomio/grms:dev bash

# Open a shell in a running container
docker exec -it django bash

# List the installed packages
docker run --rm registry.gitlab.com/yroomio/grms:dev uv pip list
```

---

## Troubleshooting

### Redis replication (role:slave)

```bash
docker exec -it redis redis-cli INFO replication
# If role:slave:
docker exec -it redis redis-cli REPLICAOF NO ONE
```

### Dependencies were not updated in dev

Dev uses the named volume `backend_venv` for `/app/.venv`.
After changing `uv.lock` or `pyproject.toml`, rebuild the image and remove the volume:

```bash
make push-dev
docker volume rm roomio_backend_venv
```
