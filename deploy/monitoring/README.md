# GRMS monitoring stack

An observability stack built on Prometheus + Grafana, with alerts to Telegram and the logs of every container collected in Loki.

## Services

| Service           | Image                            | Port | Description                                     |
| ----------------- | -------------------------------- | ---- | ----------------------------------------------- |
| **prometheus**    | `prom/prometheus:v3.13.5`        | 9090 | Collects and stores metrics (30-day retention)  |
| **grafana**       | `grafana/grafana:13.3.2`         | 3000 | Dashboards and visualization                    |
| **alertmanager**  | `prom/alertmanager:v0.35.1`      | 9093 | Alert routing → Telegram                        |
| **node-exporter** | `prom/node-exporter:v1.13.1`     | 9100 | Host system metrics                             |
| **blackbox**      | `prom/blackbox-exporter:v0.30.0` | 9115 | HTTP/HTTPS availability probes                  |
| **loki**          | `grafana/loki:3.7.11`            | 3100 | Stores container logs (14-day retention)        |
| **alloy**         | `grafana/alloy:v1.22.0`          | —    | Reads the logs of every container on the host → Loki |

All services run on the shared `roomio_net` network (external, created by the main `docker-compose.yml`).

## Quick start

```bash
# From deploy/monitoring/

# 1. Create .env and targets/blackbox-https.yml from the examples
make init
# Fill in the values in .env (see "Environment variables")
# Add your domains to targets/blackbox-https.yml

# 2. Start the stack
make up
```

## Environment variables (`.env`)

| Variable                 | Description                                           |
| ------------------------ | ----------------------------------------------------- |
| `GRAFANA_VIRTUAL_HOST`   | Grafana domain (`grafana.domain.com`)                 |
| `GRAFANA_ADMIN_PASSWORD` | Grafana admin password                                |
| `TELEGRAM_BOT_TOKEN`     | Telegram bot token for alerts                         |
| `TELEGRAM_CHAT_ID`       | ID of the chat/channel that receives alerts           |
| `LETSENCRYPT_EMAIL`      | Email for Let's Encrypt (SSL certificates)            |
| `LOKI_RETENTION_PERIOD`  | How long to keep logs (default `336h` = 14 days)      |

> **Never commit** `.env` to git.

## Metric sources (scrape)

| Job              | Target                                   | Interval |
| ---------------- | ---------------------------------------- | -------- |
| `prometheus`     | `prometheus:9090`                        | 30 s     |
| `node-exporter`  | `node-exporter:9100`                     | 30 s     |
| `django`         | `django:8000`                            | 30 s     |
| `rabbitmq`       | `rabbitmq:15692`                         | 30 s     |
| `blackbox-login` | `django:8000/api/v1/users/access-token/` | 60 s     |
| `blackbox-https` | from `targets/blackbox-https.yml`        | 30 s     |

Django metrics are filtered with `metric_relabel_configs`: only `offline_gateway_*`, `django_*`, `python_*`, `mq_*` and `up` are kept.

## Alerts

The rules live in `rules/`. Every alert is delivered to Telegram through Alertmanager.

| File                | Alert                         | Condition                                           |
| ------------------- | ----------------------------- | --------------------------------------------------- |
| `backend.yml`       | `TenantGatewaysOffline`       | `offline_gateway_devices_total > 0` for 2 min       |
| `node-exporter.yml` | `HostHighCpuLoad`             | CPU > 80% for 10 min                                |
|                     | `HostOutOfMemory`             | Free memory < 10% for 5 min                         |
|                     | `HostOutOfDiskSpace`          | Free disk space < 10% for 5 min                     |
|                     | `HostDiskWillFillIn24Hours`   | Disk fills up within 24 h (6 h trend)               |
| `services.yml`      | `ServiceDown`                 | `up == 0` for 2 min                                 |
| `login.yml`         | `LoginEndpointDown`           | POST /api/v1/users/access-token/ fails for 2 min    |
| `rabbitmq.yml`      | `RabbitmqQueueBacklog`        | Queue > 1000 ready messages for 5 min               |
|                     | `RabbitmqHighUnackedMessages` | > 1000 unacknowledged messages for 5 min            |
| `ssl_expiry.yml`    | `TLSCertExpiringSoon`         | SSL certificate expires in less than 30 days        |

## File layout

```
monitoring/
├── docker-compose.yml          # Service definitions
├── prometheus.yml              # Prometheus config (scrape + alerting)
├── env.example                 # Environment variable template
│
├── rules/                      # Prometheus alert rules
│   ├── backend.yml             # IoT device alerts (gateway offline)
│   ├── node-exporter.yml       # System alerts (CPU, RAM, disk)
│   ├── services.yml            # Service availability (up/down)
│   ├── login.yml               # Login endpoint check
│   ├── rabbitmq.yml            # RabbitMQ queue alerts
│   └── ssl_expiry.yml          # SSL certificate expiry
│
├── targets/
│   ├── blackbox-https.example.yml  # Template for the HTTPS domain list
│   └── blackbox-https.yml          # Live domain list (gitignored)
│
├── alertmanager/
│   └── alertmanager.yml        # Routing and the Telegram message template
│
├── blackbox/
│   └── blackbox.yml            # Probe modules (https_2xx, https_relaxed, login_post)
│
├── loki/
│   └── config.yml              # Log storage (filesystem, retention)
│
├── alloy/
│   └── config.alloy            # Collects container logs through the Docker API → Loki
│
└── grafana/
    ├── dashboards/             # JSON dashboards (django, node_exporter, rabbitmq)
    └── provisioning/           # Automatic provisioning of datasources and dashboards
```

## Adding HTTPS domains to monitor

`targets/blackbox-https.yml` is gitignored. Prometheus re-reads it every **5 minutes** without a restart.

```yaml
# targets/blackbox-https.yml
- targets:
    - https://api.your-domain.com
    - https://your-domain.com
```

## Reloading the Prometheus config without a restart

```bash
make reload
# or directly:
# curl -X POST http://localhost:9090/-/reload
```

## Grafana

Grafana is served at `https://$GRAFANA_VIRTUAL_HOST`. Dashboards and datasources are provisioned automatically from `grafana/provisioning/` on startup.

Built-in dashboards: **Django**, **Node Exporter**, **RabbitMQ**.

## Logs (Loki)

Alloy reads the stdout/stderr of **every** container on the host (through `docker.sock`, read-only) and ships it to Loki. To browse: Grafana → **Explore** → datasource **Loki**.

Labels: `service` (the compose service name: `django`, `celery-default`, `mq-async`, `proxy`, …), `container`, `project`, `level` (for Django/Celery lines). Everything else (`request_id`, `tenant_id`, `user_id`, `task`, `device_id`) is inside the line and is filtered in the query.

```logql
# Everything for one request: nginx, django, celery, mq-async
{project=~".+"} |= "7a7741bf4f7848e48250149c7ca63048"

# Backend errors over a period
{service="django", level="ERROR"}

# With DJANGO_LOG_FORMATTER=json: filter by fields
{service=~"django|celery-.*"} | json | tenant_id="..." | level="WARNING"

# nginx: 5xx and slow requests (JSON access log, see below)
{service="proxy"} | json | status >= 500
{service="proxy"} | json | request_time > 1
```

**Linking nginx and the backend.** nginx-proxy writes a JSON access log with a `request_id` field and passes the same id to the backend in the `X-Request-ID` header (`deploy/nginx/proxy.conf`, `LOG_FORMAT` of the `proxy` service). The `proxy` line and the `django`/`celery-*` lines of one request share that id.

Django's text formats are searched with `|=`; for field filters (`| json | tenant_id=...`) set `DJANGO_LOG_FORMATTER=json` in `deploy/.env`.

### Logs Drilldown

Grafana 12+ ships the **Drilldown → Logs** app: a list of services with volume and error graphs, click-to-filter by `level` and fields, and a **Patterns** tab (similar lines grouped into templates, showing who writes the most to the log). No queries needed. Services come from the `service` label (Loki copies it into `service_name` itself); `loki/config.yml` enables `volume_enabled` and `pattern_ingester` for this. JSON log fields (`tenant_id`, `task`, `request_id`) appear as filters with `DJANGO_LOG_FORMATTER=json`.

Loki's `/ready` answers 503 ("Ingester not ready") with this single-binary config, on 3.7.9 as well as 3.7.11, while ingestion and queries work. Nothing probes it today; keep that in mind before adding a healthcheck on `/ready`.

### Upgrading Grafana

Grafana's database migration on a major version change is irreversible: back up the volume before upgrading, with Grafana stopped (it is a SQLite file):

```bash
docker stop grafana
docker run --rm -v monitoring_grafana_data:/data -v "$PWD":/backup alpine \
  tar czf /backup/grafana_data-$(date +%F).tgz -C /data .
```
