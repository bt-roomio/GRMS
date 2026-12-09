# Infrastructure upgrade (December 2026)

Every infrastructure service moves to its latest stable version. The application code does not
change. Each step runs on its own and rolls back on its own. PostgreSQL and RabbitMQ data moves
to **new** volumes and the old volumes are left as they are, so a rollback means switching back
to the old volume.

## Versions

| Service | Before | After | How it is upgraded |
| --- | --- | --- | --- |
| PostgreSQL + TimescaleDB | 16.9 + 2.21.0 | **18.7 + 2.32.2** | dump/restore into a new volume, `scripts/pg-upgrade-18.sh` |
| PgBouncer | 1.25.1 | 1.26.1 (fixes CVE-2026-6668 and CVE-2026-107348) | image change |
| Redis (`redis`, `redis-broker`) | `7-alpine` (unpinned tag) | **8.12.1** | image change, the broker data is read in place |
| RabbitMQ | 3.13.7 (community support ended) | **4.4.1** | blue-green into a new volume, `scripts/rabbitmq-upgrade-4.sh` |
| nginx-proxy | 1.11.0 (nginx 1.31.1) | 1.11.8 (nginx 1.31.10) | image change |
| acme-companion | 2.5.2 | 2.8.3 | image change |
| Prometheus | v2.53.0 (LTS) | **v3.13.5** (current LTS) | image change |
| Grafana | 12.4.14 | **13.3.2** | image change |
| Alertmanager / node-exporter / blackbox | 0.27.0 / 1.8.2 / 0.25.0 | 0.35.1 / 1.13.1 / 0.30.0 | image change |
| Loki / Alloy | 3.7.9 / 1.21.3 | 3.7.11 / 1.22.0 | image change (Loki 4.0 is still RC only) |
| CI (`test`) | timescaledb 2.21.0-pg16, redis 7 | 2.32.2-pg18, redis 8.12.1 | `.gitlab-ci.yml` |

**Why nginx 1.31 and not 1.30.** nginx-proxy is only built on the nginx mainline branch (odd
versions). We already run 1.31.1, which is newer than stable 1.30. Getting 1.30 would mean
building nginx-proxy ourselves and maintaining that build by hand. nginx itself recommends
mainline for production, and fixes land there first.

Unchanged: `autoheal` 1.2.0 (no newer release), docker CLI 28 in the backend image (29 needs
Docker Engine with API ≥ 1.44 on the hosts), and the `mqtt-broker`, `grms_front` and
`node-red-nodes` images, which are built in other repositories.

## Before you start

1. Update `deploy/` on the server (git pull). **After that, `make up-infra`, `make up-app` and
   `make up-all` fail** with `external volume "grms_pg18_data" not found` until steps 3 and 4 are
   done. This is a safeguard: without it `up` would start an empty database and `entrypoint.sh`
   would run the migrations on it. Running containers are not affected. `--no-deps` does not
   help: compose still checks the volumes of every service in `depends_on`. So nothing that
   depends on `postgres` or `rabbitmq` can be recreated either: `pgbouncer`, the application,
   `make deploy-backend` and the CI deploy. `proxy`, `letsencrypt`, `redis` and `redis-broker`
   can. Do not run a CI deploy until step 4 is done.
2. Take a fresh backup: `./make_backup.sh`. Disable the nightly backup cron for steps 3–4.
   **Check the backend image.** If the application runs a tag passed in the shell
   (`BACKEND_IMAGE_TAG=... make up ...`) while `.env` says another one, `make up s="..."` after
   steps 3–4 recreates the services from the `.env` tag. The scripts compare the running image with
   the configured one, warn in `preflight` and print the start command with the right
   `BACKEND_IMAGE_TAG=`. Better still, put the running tag into `.env` before you start.
3. Run every command below from `deploy/`. On production servers add `ENV=prod`. Run the scripts
   as a user with docker access; the default work directory under `/var/backups` needs `sudo -E`.

**Run steps 3 and 4 in one window, one right after the other, and start the application only
after both.** Every application service depends on `pgbouncer` → `postgres` and on `rabbitmq`, so
its `make up` fails while either new volume is missing (found on production: after step 3 alone
the application could not be started). Step 3 goes first: it drains the queues through
`mq-async`/`pms-handler`, which step 4 stops. After step 4 start `pgbouncer`, then the services
both scripts stopped (they print the lists).

## Step 1. No downtime: PgBouncer, nginx-proxy, monitoring

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull pgbouncer proxy letsencrypt
make up s="proxy letsencrypt" ENV=prod             # pgbouncer is recreated after step 4

cd monitoring
make pull                                          # pull the images first, while Grafana runs
docker stop grafana                                # copy the SQLite database only while stopped
docker run --rm -v monitoring_grafana_data:/d -v "$PWD":/b alpine tar czf /b/grafana-12.tgz -C /d .
make up ENV=prod
```

- Grafana 13 migrates its database in `grafana_data` irreversibly. Rollback: go back to the
  12.4.x image and unpack `grafana-12.tgz`. The volume name depends on the project:
  `docker volume ls | grep grafana`.
- The Grafana memory limit in `monitoring/docker-compose.prod.yml` went from 256M to 512M. In the
  rehearsal, idle Grafana 13 used ~230 MB and was OOM-killed three times on startup (exit 137)
  under the old limit.
- Prometheus 3 keeps writing to the same TSDB. Only v2.55+ can read it back, so roll back to
  `prom/prometheus:v2.55.1`, not v2.53. The config and rules pass `promtool check` in v3. The
  rules and dashboards use neither `le="..."` nor `holt_winters`, both of which changed in v3.

## Step 2. Redis 8 (seconds of downtime)

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml pull redis redis-broker
docker stop redis-broker                           # the AOF is flushed on stop, so the copy is consistent
docker run --rm -v roomio_redis_broker_data:/d -v "$PWD":/b alpine tar czf /b/redis-broker-7.tgz -C /d .
make up s="redis redis-broker" ENV=prod
make ps   # both healthy, celery-* reconnected: make logs s=celery-default
docker exec celery-default celery -A config inspect ping -t 10    # every worker answers
docker exec redis-broker sh -c 'for q in critical default low realtime; do redis-cli llen $q; done'
```

On production the `default`, `low` and `realtime` workers logged "Connected to redis://" after the
restart but took no tasks (the queues kept growing, `inspect ping` got no answer from them). Restart
them: `docker restart celery-default celery-low celery-realtime` (a restart, not `make up`, which
would fail on the volumes until step 4).

The cache (`redis`) is not persisted; Redis 8 reads the Celery queues (`redis-broker`, AOF) in
place. Redis 7 cannot read the Redis 8 format back. Rollback: the `redis:7-alpine` tag, and
unpack `redis-broker-7.tgz` into the volume.

## Step 3. RabbitMQ 3.13 → 4.4 (a few minutes of downtime)

3.13 cannot go straight to 4.4: in place it takes 4.0 → 4.2 → 4.4 with feature flags enabled at
every step. We have a single node and short-lived messages, so the script does something simpler:
it drains the queues, exports the definitions (vhosts, users, permissions, queues, exchanges,
bindings, policies), starts 4.4 on a new volume `grms_rabbitmq4_data` and imports them there.

```bash
ENV=prod scripts/rabbitmq-upgrade-4.sh preflight   # no downtime: reads 3.13, pulls the image
ENV=prod scripts/rabbitmq-upgrade-4.sh migrate
# the application stays down: go on with step 4 right away
```

What `migrate` does:

1. Stops the producers: `mqtt`, `backend`, `celery-*`, `mews-websocket`.
2. Waits for `mq-async` and `pms-handler` to drain the queues. A queue without a consumer (e.g.
   `fromGRMS` for the stopped `mqtt-broker`) does not empty. The script shows it and asks whether
   to go on. Its messages stay in the old volume.
3. Saves a topology snapshot, exports the definitions and stops 3.13.
4. Starts 4.4, imports the definitions and checks the snapshot: everything that existed on 3.13
   must be on 4.4.

Note: RabbitMQ loses non-persistent messages on any restart, even in durable queues. The upgrade
is no different.

`preflight` stops the migration if it finds something 4.x rejects: policies with `ha-*`,
`queue-mode` or `queue-version`, or queues with `x-queue-mode` / `x-queue-version=1`. Transient
non-exclusive queues and global QoS are disabled by default in 4.3+. GRMS does not use them, but
nobody has checked `mqtt-broker`, so `rabbitmq/20-grms.conf` allows them for now. If `preflight`
does not list any and `rabbitmq-diagnostics check_if_any_deprecated_features_are_used` is clean on
4.4, both permits can go.

**RabbitMQ rollback.** In `docker-compose.yml`, set `image: rabbitmq:3.13-management` for
`rabbitmq`, remove the `20-grms.conf` line and mount the old volume:

```yaml
    volumes:
      - rabbitmq313_data:/var/lib/rabbitmq
# ...
volumes:
  rabbitmq313_data:
    external: true
    name: roomio_rabbitmq_data   # the name from /var/backups/grms-rabbitmq4-upgrade/old_volume
```

then `docker compose ... rm -sf rabbitmq && make up s=rabbitmq ENV=prod`. Messages that already
arrived on 4.4 are lost by the rollback.

## Step 4. PostgreSQL 16 → 18 (downtime for the dump/restore)

```bash
ENV=prod scripts/pg-upgrade-18.sh preflight        # no downtime: sizes, roles, catalog, disk space, pulls the images
ENV=prod scripts/pg-upgrade-18.sh migrate          # optionally WORK_DIR=/big/disk JOBS=4
make up s="pgbouncer" ENV=prod
make up s="<services stopped by steps 3 and 4>" ENV=prod   # both scripts print their lists
make logs s=mq-async                               # reconnected; same for pms-handler, mqtt
```

**Production needs one fix before `migrate`.** Its TimescaleDB catalog records version 2.20.3
while the extension is 2.21.0 (`_timescaledb_catalog.metadata`, key `timescaledb_version`): the
database was once restored from a 2.20.3 dump, and that `timescaledb_post_restore()` failed on the
same mismatch. `ALTER EXTENSION timescaledb UPDATE` refuses such a catalog ("catalog version
mismatch"), so `migrate` would stop at step 2, in the middle of the downtime. `preflight` reports
it and prints the fix. It touches one row, no downtime needed, on 16:

```sql
UPDATE _timescaledb_catalog.metadata SET value = '2.21.0' WHERE key = 'timescaledb_version';
```

The catalog tables already have the 2.21.0 layout (`CREATE EXTENSION` made them on that restore,
and production has run on them since); only the version row came from the old dump.

If the cluster holds databases besides `POSTGRES_DB`, `preflight` stops: they are not migrated.
`SKIP_OTHER_DBS=1` goes on anyway; they stay in the 16 volume.

What `migrate` does:

1. Stops everything that writes to the database (the application, `mqtt`, `pgbouncer`).
2. Starts the old volume on `timescaledb:2.32.2-pg16` with background jobs off and runs
   `ALTER EXTENSION timescaledb UPDATE`: the TimescaleDB version must be the same for the dump
   and the restore. It also re-stores the `POSTGRES_USER` password from `.env` as SCRAM: the 18
   image only accepts scram-sha-256 over TCP, and an old md5 hash would lock everyone out.
3. Records the exact row count of every table, plus the list of hypertables, jobs and sequence
   values.
4. Runs a parallel `pg_dump` in `-Fd` format and saves the roles with `pg_dumpall --roles-only`.
5. Starts PG18 on a new volume `grms_pg18_data` and restores the database between
   `timescaledb_pre_restore()` and `timescaledb_post_restore()`. The schema and the TimescaleDB
   catalog are restored strictly serially, the data and the indexes in parallel. A plain
   `pg_restore -j` fails here on TimescaleDB catalog foreign keys; this was confirmed in the
   rehearsal.
6. Runs `ANALYZE` and the checks: row counts, metadata, no `ts_insert_blocker` on chunks (the
   cause of the "invalid INSERT on the root table of hypertable" incident), valid indexes.

If the checks fail, the application stays stopped. Re-run them with `scripts/pg-upgrade-18.sh
verify`. If it fails midway, `migrate` can be run again: it starts over from the old volume (add
`DISCARD_NEW_VOLUME=1` if the 18 volume has already been created).

`pg_dump: warning: there are circular foreign-key constraints ... continuous_agg` is a normal
TimescaleDB warning and does not affect the result.

The duration grows with the database size. In the rehearsal, 250 MB (2 million telemetry rows,
half of the chunks compressed) took ~20 seconds end to end. The slowest parts are the exact
`count(*)` over compressed chunks and building the indexes.

Before step 4, any login role other than `POSTGRES_USER` that still has an md5 password must get a
new one on 16 (`SET password_encryption = 'scram-sha-256'; ALTER ROLE ... PASSWORD ...`);
`preflight` lists such roles.

**PostgreSQL rollback.** In `docker-compose.yml`, give `postgres` exactly `2.32.2-pg16`: the
extension in the old volume has already been updated and 2.21 will not load it. Then mount the old
volume:

```yaml
    image: timescale/timescaledb:2.32.2-pg16
    volumes:
      - pg16_data:/var/lib/postgresql/data
# ...
volumes:
  pg16_data:
    external: true
    name: roomio_pg_data   # the name from /var/backups/grms-pg18-upgrade/old_volume
```

then `docker compose ... rm -sf postgres && make up s="postgres <stopped services>" ENV=prod`.
Anything already written to PG18 is lost by the rollback.

## After the upgrade

- After a week of stable operation, delete the old volumes. Check their names first:
  `docker volume rm roomio_pg_data roomio_rabbitmq_data`. Delete the dumps in `/var/backups/grms-*`.
  The compose files no longer mention the old volumes, so `make down-v` does not touch them.
- Re-enable the backup cron. `make_backup.sh` works unchanged: it runs `pg_dump` 18 from the
  `postgres` container.

## New host and local development

On a host without data, run `make init-volumes` once: it creates `grms_pg18_data` and
`grms_rabbitmq4_data`. If the host has old volumes (`*_pg_data`, `*_rabbitmq_data`), the command
refuses to run. Then either migrate the data with the same scripts (without `ENV`), or start with
empty volumes: `make init-volumes FORCE=1`. On a host that is already migrated it only reports
that the volumes exist.

## Production upgrade (9 December 2026)

Done with these scripts in the order above. Downtime 14 minutes (18:21–18:35), of which 5 were
the RabbitMQ drain timeout: `/attributes` held 2 unacknowledged messages that never cleared (they
stay in the 3.13 volume). The PostgreSQL migrate took 6.5 minutes with `JOBS=3` (dump 517 MB):
98 tables identical, verification passed. Two problems came up and are fixed above: `make up`
of single services fails until both steps are done, and the Celery workers needed a restart after
Redis 8.

## What the rehearsal covered

**On a copy of the production data (9 December 2026, an isolated stack on the production host).**
`roomio_db` copied from production with `pg_dump` (2.2 GB, `shuttle_ts_kv` 302 chunks, 220
compressed), the production RabbitMQ topology (8 durable queues, without users) plus a test
exchange, binding, transient queue and a persistent message in `fromGRMS`:

- `pg-upgrade-18.sh migrate` stopped at step 2 on the catalog version (above). This is what found
  it. After the fix the re-run resumed from the 16 volume and passed: 98 tables with identical row
  counts, hypertables, jobs and sequences identical, no `ts_insert_blocker` on chunks, no invalid
  indexes. About 8 minutes with `JOBS=2` under the stand's 640M limit (dump 517 MB).
- The prod backend image (`refactor-c08e9ffc`) through PgBouncer 1.26.1 on PG18: `migrate --check`
  clean, `manage.py check` clean, all 69 models queried through the ORM, reads from compressed and
  plain chunks, inserts into a compressed and the current chunk. `run_job` of the compression policy
  works.
- Redis 8.12.1 read the broker AOF of Redis 7; cache, channel layer (uuidjson) and the Celery
  broker work.
- `rabbitmq-upgrade-4.sh migrate`: the topology matched, the message without a consumer stayed in
  the 3.13 volume, the transient queue came over with its binding (allowed by `20-grms.conf`).
  pika (passive declare of the 8 queues, publish/get) and aio-pika (`set_qos`, declare, consume)
  work on 4.4.
- Rollback: the 16 volume starts on `2.32.2-pg16` with the data in place.
- On production itself (read-only): no global QoS, no transient queues, no deprecated features,
  no `ALTER DATABASE`/`ALTER SYSTEM` settings; `rabbitmq_federation` is enabled on 3.13 but has no
  upstreams, so 4.4 does not need it.

**Earlier, on a synthetic copy** of this stack in an isolated VM (colima, Docker 29.5, Compose 5.8, `ENV=prod`):

- PG16 + TimescaleDB 2.21 with the schema from the real Django migrations, 2 million rows in
  `shuttle_ts_kv` (61 chunks, 30 compressed), card logs. After `migrate`, all 82 tables,
  hypertables, jobs and sequences matched. Inserts into an existing uncompressed chunk and into a
  compressed chunk work. `run_job` of the compression policy works on PG18. Django
  `migrate --check` and the ORM work. PgBouncer 1.26.1 → PG18 works.
- A role with an md5 password hash: `migrate` re-stores it as SCRAM, and logging in through
  PgBouncer on PG18 works.
- A failure midway (`migrate` stopped after the dump) → the next `migrate` started over from the
  old volume. Rolling back to the old volume on `2.32.2-pg16` brings the original data back.
- RabbitMQ 3.13.7 with the GRMS queues, a topic exchange, a binding, a policy, a second vhost and
  a user → 4.4.1: the topology matched. pika 1.3.2 and aio-pika 9.5.5 with the
  `pms_handler`/`mq_async` patterns (passive declare, `set_qos`, publish/consume) work. No
  deprecated features are in use. Persistent messages left in a queue without a consumer stay in
  the 3.13 volume. Rolling back to 3.13 works.
- `up postgres` without the migration fails on the external volume; `up --no-deps` of the other
  services goes through.
- Monitoring: `promtool check config` passes, all 11 rules are loaded, Alertmanager is connected
  through API v2, and the `rabbitmq` (4.4), `node-exporter`, `blackbox-login` and `prometheus`
  targets are `up`. Grafana 13 under the 512M limit: no restarts, ~340 MB in use, the three
  dashboards and both datasources are healthy. Loki receives the logs of every container through
  Alloy.
