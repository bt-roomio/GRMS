# roomio GRMS — Deploy

How to deploy and manage the services.

## Layout

```
deploy/
├── docker-compose.yml          # Base configuration (prod)
├── docker-compose.override.yml # Local development (applied automatically)
├── docker-compose.prod.yml     # Prod specifics: resource limits, closed ports
├── docker-compose.nodered.yml  # Node-RED multi-tenant
├── Makefile                    # Management commands
├── env.example                 # Environment variable template
├── .env.nodered.example        # Template for a Node-RED tenant
├── UPGRADE.md                  # Infrastructure upgrade (PostgreSQL 18, RabbitMQ 4.4, ...)
├── scripts/                    # Data migration scripts used by UPGRADE.md
├── rabbitmq/                   # RabbitMQ config overrides (conf.d)
├── nginx/
│   ├── proxy.conf              # Backend headers for every host (+ X-Request-ID)
│   └── vhost.d/                # nginx-proxy per-vhost configs, without proxy_set_header
└── monitoring/                 # Prometheus + Grafana + Alertmanager + Loki
```

## Profiles

| Profile   | Services                                                           |
| --------- | ------------------------------------------------------------------ |
| `infra`   | postgres, pgbouncer, redis, redis-broker, rabbitmq                 |
| `app`     | backend (django), celery-\*, mq-async, mews-websocket, pms-handler |
| `iot`     | mqtt                                                               |
| `front`   | frontend                                                           |
| `proxy`   | nginx-proxy, letsencrypt                                           |
| `nodered` | nodered (single-tenant, through the main compose)                  |

---

## First run (production)

### 1. Environment variables

```bash
cp env.example .env
# Fill in .env: the required fields are marked "change_me"
```

Key variables:

- `POSTGRES_PASSWORD`, `RABBITMQ_DEFAULT_PASS`, `DJANGO_SECRET_KEY`: set to random strings
- `API_VIRTUAL_HOST`, `FRONTEND_VIRTUAL_HOST`: the server's domains
- `LETSENCRYPT_EMAIL`: email for the SSL certificates
- `BACKEND_IMAGE_TAG`: image tag (`dev` or `latest`)

### 2. Start the infrastructure

The Postgres and RabbitMQ volumes are declared `external`: on a new host they are created once,
otherwise `up` fails with `external volume "grms_pg18_data" not found`. This is on purpose: on a
server whose data is still in the old volumes (PostgreSQL 16 / RabbitMQ 3.13), `up` will not
start an empty database but report that the upgrade has to run first ([UPGRADE.md](UPGRADE.md)).

```bash
make init-volumes   # only on a new host without data
make up-infra
```

Wait until every service is `healthy`:

```bash
make ps
```

### 3. Initial Django setup

```bash
make migrate
make shell s=backend
# Inside the container:
python manage.py createsuperuser
python manage.py create_tenant
```

### 4. Start the application

```bash
make up-app         # infra + Django + Celery
make up-iot         # + MQTT
make up-front       # + Frontend
make up-proxy       # + nginx-proxy + SSL
```

Or everything at once:

```bash
make up-all
```

---

## Local development

`docker-compose.override.yml` is applied **automatically** when running without `-f`.

Differences from prod:

- Bind mount of the code (`../backend:/app`): hot reload without rebuilding the image
- Open ports: postgres `5433`, pgbouncer `6432`, redis `6379/6380`, rabbit `15672`
- Django runs under `uvicorn --reload` (not gunicorn); `daphne` is not in the image (dev dependency)
- The frontend runs under `yarn dev` (Vite dev server on port `5173`)
- `nginx-proxy` and `letsencrypt` are not started

### Running the backend in dev

```bash
make up-app
# The backend is at http://localhost:8000
```

### Running the frontend in dev

```bash
dc --profile infra --profile app --profile front up -d
# The frontend is at http://localhost:5173
```

---

## Deploying updates

### Update the whole application

```bash
make deploy
# git pull + docker pull + restart of the app services
```

### Update only the backend and the workers

```bash
make deploy-backend
```

### Pull images without restarting

```bash
make pull
```

---

## Managing services

```bash
make ps                    # status of every container
make logs s=backend        # service logs (Ctrl+C to exit)
make logs                  # logs of every service
make restart s=backend     # restart a service
make shell s=backend       # bash inside the container
make down                  # stop every service
make down-v                # stop and remove volumes (CAUTION: deletes data!)
```

### Django commands

```bash
make migrate               # apply migrations
make collectstatic         # collect static files
make shell s=backend       # enter the container and run commands by hand
```

---

## Node-RED (multi-tenant)

Each tenant is a separate container with its own volume and domain.

### Automatically (on tenant creation)

With `NODERED_PROVISIONING_ENABLED=True`, creating a tenant (admin API or `create_tenant`)
queues a task on `celery-low` that:

1. creates a Cloudflare `CNAME <slug>.nodered.<NODERED_BASE_DOMAIN>` → `NODERED_DNS_TARGET`
   (`API_VIRTUAL_HOST` by default), DNS-only. Without `NODERED_BASE_DOMAIN` the host of
   `FRONTEND_DOMAIN` is used;
2. writes `.env.nodered.<slug>` from `.env.nodered.example`;
3. runs `docker compose ... --project-name nodered-<slug> up -d`;
4. sets `https://<slug>.nodered.<domain>` in the tenant's general settings (`roomio_node_url`).

`<slug>` is the tenant name as `[a-z0-9-]` (`Flamingo Hotel` → `flamingo-hotel`).
The status and the error are in `tenant.additional_info["nodered"]`; to retry:
`docker exec -it django python manage.py provision_nodered <id|title>`.

`delete_tenant` stops the container (`down`, the volume with the flows is kept), renames the env
file to `.env.nodered.<slug>.removed` and deletes the DNS record.

The domain must be inside the `CLOUDFLARE_ZONE_ID` zone, otherwise provisioning stops with the
error "outside the Cloudflare zone" without creating any record.

The name of a deleted tenant is free again: creating it again reuses it, and the volume with the
previous hotel's flows is deleted (`.removed` marks that the name was taken once).

Needed: `CLOUDFLARE_API_TOKEN` (Zone.DNS:Edit), `CLOUDFLARE_ZONE_ID`, and on the host
`docker login registry.gitlab.com` (the config is mounted from `DOCKER_CONFIG_DIR`, `~/.docker` by default).
`celery-low` gets `/var/run/docker.sock`, which is root access to the host.

### Preparing a tenant by hand

```bash
cp .env.nodered.example .env.nodered.nines
# Fill in TENANT_NAME, NODERED_TENANT_ID, NODERED_VIRTUAL_HOST
```

### Managing tenants

```bash
make nodered-up-nines          # start a tenant
make nodered-down-nines        # stop it
make nodered-restart-nines     # restart it
make nodered-logs-nines        # logs
make nodered-pull-nines        # update the image

make nodered-up-all            # start all (NODERED_TENANTS)
make nodered-down-all          # stop all
```

By default `NODERED_TENANTS` is every `.env.nodered.<name>` in this folder (except `example` and `*.removed`).
To override: `make nodered-up-all NODERED_TENANTS="nines map"`.

---

## Monitoring

Stack: Prometheus + Grafana + Alertmanager + Blackbox Exporter + Node Exporter + Loki/Alloy
([monitoring/README.md](monitoring/README.md)).

```bash
cd monitoring/
cp .env.example .env          # fill in GRAFANA_ADMIN_PASSWORD, TELEGRAM_BOT_TOKEN, etc.
docker compose up -d
```

Grafana is served at `GRAFANA_VIRTUAL_HOST` (through nginx-proxy) or directly on port `3000`.

### Blackbox targets (HTTPS monitoring)

`monitoring/targets/blackbox-https.yml` is **not in git** (server-specific).
Create it from the template:

```bash
cp monitoring/targets/blackbox-https.example.yml monitoring/targets/blackbox-https.yml
# Fill in your domains
```

### Alertmanager (Telegram)

The `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` secrets are set in `monitoring/.env`.
`monitoring/alertmanager/alertmanager.yml` uses `${...}`, substituted by `envsubst` when the container starts.

---

## Prod mode (resource limits)

```bash
make up-all ENV=prod
# Applies docker-compose.prod.yml on top of the base file
```

The prod file adds CPU/memory limits for every service and closes the external ports.

---

## Troubleshooting

### PostgreSQL does not start (WAL corruption)

If postgres was killed with `signal 9` during recovery and cannot start:

```bash
make down
docker compose --profile infra up postgres -d   # start only postgres and wait

# If signal 9 keeps happening, reset the WAL (dev only, loses data):
docker compose --profile infra stop postgres
docker run --rm -u postgres \
  -v grms_pg18_data:/var/lib/postgresql \
  timescale/timescaledb:2.32.2-pg18 \
  pg_resetwal -f /var/lib/postgresql/18/docker
docker compose --profile infra up postgres -d
```

### Django cannot find Django (No module named 'django')

In dev, the bind mount `../backend:/app` hides `.venv`. The fix, the named volume `backend_venv`, is already set up in `docker-compose.override.yml`. When the dependencies change, remove the volume:

```bash
docker volume rm roomio_backend_venv
```

and rebuild the image: `make build` (from `backend/`).

### pgbouncer unhealthy

pgbouncer listens on port `5432` inside the container (not `6432`). The healthcheck checks `5432`.

### A service cannot find a dependency (no such service)

With an explicit `-f`, every profile has to be listed. Use the `make` commands: they already include the right profiles.
