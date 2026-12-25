# Compression and retention for `shuttle_ts_kv`

A production runbook: how to enable TimescaleDB compression and retention for
telemetry, in what order, how to monitor it and how to roll back.

## Contents

1. [Context](#1-context)
2. [Decision and order of steps](#2-decision-and-order-of-steps)
3. [How to run manual commands](#3-how-to-run-manual-commands)
4. [Step 0. Preparation](#4-step-0-preparation)
5. [Step 1. Remove the DELETE tasks](#5-step-1-remove-the-delete-tasks)
6. [Step 2. Pilot on one chunk](#6-step-2-pilot-on-one-chunk)
7. [Step 3. Migration: compression and policy](#7-step-3-migration-compression-and-policy)
8. [Step 4. Compressing the backlog](#8-step-4-compressing-the-backlog)
9. [Step 5. Retention](#9-step-5-retention)
10. [Monitoring](#10-monitoring)
11. [Rollback](#11-rollback)
12. [Limitations once enabled](#12-limitations-once-enabled)

---

## 1. Context

Both environments: TimescaleDB 2.21.0, PostgreSQL 16, compression and retention are not configured.

| | `grms` (2026-11-10) | `cloud` (2026-11-05) |
|---|---|---|
| Whole database | 46 GB | 121 GB |
| `shuttle_ts_kv` heap | 14.8 GB (~83 bytes/row, normal) | 50 GB (~14 GB of data, ~36 GB of free space) |
| `shuttle_ts_kv` indexes | 31 GB (2/3 of the table) | 69 GB (~30 GB needed, ~39 GB of free space) |
| Rows | ~191M | ~214M |
| Data since | 2025-02 | 2025-10 |
| Growth | ~4.2 GB per month (~1.5 GB heap + ~2.7 GB indexes) | |
| `*_LOGS` logs | ~2–3K rows per week, negligible | ~107K rows per day, 42% of written bytes |
| Heap bloat (the largest chunk) | 31% free space | 91% free space |

**`grms`: the problem is volume and indexes, not bloat.** Telemetry is stored row by row, each row takes
~83 bytes of heap and ~175 bytes in four indexes. The table grows by ~50 GB a year. Compression
solves this directly: a columnar format and no per-row indexes on old chunks.

**`cloud`: the problem is bloat from deleted logs.** Reasons:

- Device logs (`*_LOGS` keys) are written to `shuttle_ts_kv` together with telemetry: ~14% of rows, ~42% of bytes
  (~107K rows and ~33 MB per day). `delete_old_logs` deleted them with `DELETE` after 7 days. Space in old
  daily chunks was freed but not reused: new rows are written only to the current chunk.
  On a July chunk `pgstattuple_approx` showed 91% free space, index density 10–57%.
- `aggregate_table_ts_kv` (deduplication) and `delete_old_logs` fail every night on `task_soft_time_limit=300`.
  `delete_old_logs` is one `DELETE` in one transaction, on a timeout it is rolled back entirely.
- Compression and retention are not configured, the table grows without limit.

Terms:

- **Compression**: TimescaleDB converts an old chunk to a columnar format. Rows are grouped by
  `segmentby`, sorted by `orderby` and packed in batches of up to 1000 values, each column is
  compressed with its own algorithm. A compressed chunk needs no per-row B-tree indexes. The data goes to a new
  internal table, the original chunk is truncated, the space returns to the OS and the bloat is gone. Reading
  is transparent for the code. In TimescaleDB ≥ 2.18 this is called *columnstore*, the old function names below
  work as aliases.
- **Retention**: a background job removes chunks older than a given age with `drop_chunks`, that is
  a `DROP TABLE` of the whole chunk. It is instant and the space returns at once. **Everything** in the chunk is deleted.

---

## 2. Decision and order of steps

**Logs are not deleted and not moved to a separate table.** They stay in `shuttle_ts_kv`, are compressed together
with telemetry and live as long as it does. There are no more regular `DELETE`s on the table, so no new bloat
appears, and the old one goes away with compression.

The price of this decision:

- logs accumulate: ~33 MB per day uncompressed, about 2–5 GB per year after compression (to be refined in the pilot);
- logs and telemetry share one retention period (step 5);
- junk keys (`Test_LOGS`, `f_LOGS`, the duplicates `RoomIo`/`roomio`/`Roomio`, `KNX`/`knx`, `Fanvil`/`fanvil`)
  are stored too. They should be removed on the gateway side, not by deleting from the database.

Order:

| Step | What | How | Risk |
|---|---|---|---|
| 0 | Off-server backup, checks | manually | — |
| 1 | Remove `delete_old_logs` and `aggregate_table_ts_kv` | code deploy | none: the tasks do not work anyway |
| 2 | Enable compression and compress **one** chunk, measure | manually, at night | low, rollback with one command |
| 3 | Migration: compression (idempotent) + a policy with a limit of chunks per run | code deploy | low |
| 4 | The policy gradually compresses the backlog; watch it, raise the limit | observation | medium: load at night |
| 5 | Retention | migration after a business decision | irreversible |

Step 1 must come before step 3: compression is incompatible with regular `DELETE`s on old data.

**Branches and deploy.** Production is built from `stable` (the `latest` image) and rolled out with the manual CI jobs
`cloud-backend` and `grms-backend` (`make $MAKE_ENV deploy-backend`). The changes of steps 1 and 3 are made in
`stable` and then merged into `dev`. The paths in this document are for `stable`. In `dev` the settings
are split across `config/settings/components/`, so merging `stable` → `dev` will conflict:
`CELERY_BEAT_SCHEDULE` in `dev` is in `config/settings/components/celery.py`.

**The migration is applied on every environment** the image is rolled out to (`entrypoint.sh` → `migrate`
when `backend` starts). This happens on **any** next deploy of `stable`, not only on the
intended one. That is why the backlog is compressed by the policy itself, limited in chunks per run, and not by a manual script: on
any environment compression goes gradually, without a single pass over the whole table. Rollout order:
first `grms` (pilot, migration, several nights of observation), then `cloud`. Before deploying step 3 on
each environment do step 0. Until `cloud` is ready, do not roll out `stable` with the migration to it.

---

## 3. How to run manual commands

Connect **directly to Postgres**, not through PgBouncer (transaction pooling does not suit
long operations and session-level `SET`):

```bash
cd ~/GRMS/deploy
docker exec -it postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"
```

At the start of every session that changes something:

```sql
SET lock_timeout = '5s';        -- fail fast instead of queueing behind other locks (and blocking inserts)
SET statement_timeout = 0;
\timing on
```

If a command fails on `lock_timeout`, repeat it later. Never wait for a lock in production: while
`ALTER`/`compress_chunk` is queued, the inserts of mq-async queue up behind it.

Run changing commands **not during a backup**: `make_backup.sh` starts `pg_dump` at 00:00 (server
time). `pg_dump` holds a lock on all tables until the dump ends, and `compress_chunk` will
wait for it.

---

## 4. Step 0. Preparation

**1. Off-server backup.** `make_backup.sh` keeps one dump in `/tmp/backups` on the same server and deletes
it before the next run. Before starting, copy the latest dump off the server
(`scp`/`rsync`) and make sure it is complete. A TimescaleDB dump is restored only with
`SELECT timescaledb_pre_restore();` … `SELECT timescaledb_post_restore();` and into the same extension version.

**2. Backup duration.** Needed to choose a window for compression (03:00 by default):

```bash
ls -l --time-style=full-iso /tmp/backups/
```

The time in the file name is the start of `pg_dump`, mtime is its end.

**3. Version and background jobs of TimescaleDB:**

```sql
SELECT extversion FROM pg_extension WHERE extname = 'timescaledb';   -- 2.32.x (before deploy/UPGRADE.md: 2.21.x)
SHOW timescaledb.max_background_workers;                             -- default 16
SELECT job_id, application_name, proc_name, hypertable_name, schedule_interval
FROM timescaledb_information.jobs;
```

**4. Disk space:**

```bash
df -h /var/lib/docker
docker exec postgres du -sh /var/lib/postgresql/18/docker/pg_wal   # PostgreSQL 16: /var/lib/postgresql/data/pg_wal
```

Compression itself needs almost no space: the compressed copy is small, the original is cleared right after.
Space is needed for a **rollback**: decompression brings back the uncompressed size (without bloat). A full rollback needs up to ~45 GB.

**5. "Before" measurements** (save the output):

```sql
SELECT pg_size_pretty(pg_database_size(current_database()));
SELECT * FROM hypertable_detailed_size('shuttle_ts_kv');
SELECT count(*) FROM show_chunks('shuttle_ts_kv');
```

**6. Are there replicas or slots** (otherwise WAL from compression will pile up):

```sql
SELECT slot_name, active, pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS lag
FROM pg_replication_slots;
```

---

## 5. Step 1. Remove the DELETE tasks

Code changes (branch `stable`):

- `config/settings.py`: remove `clean_logs` (00:00) and `aggregate-ts-kv` (03:00) from `CELERY_BEAT_SCHEDULE`;
- `config/celery.py`: remove their routes from `task_routes`;
- `apps/shuttle/tasks.py`: remove `delete_old_logs`, `aggregate_table_ts_kv` and `deduplicate_ts_kv`
  (there are no other calls).

`celery-beat` runs as `celery -A config beat` without `--scheduler`, and `CELERY_BEAT_SCHEDULER` is not
set. So the `PersistentScheduler` from the settings is used, not `django_celery_beat` (the app is
installed but not used). After a restart with the new config the removed entries disappear from the
schedule by themselves. Deploy: the CI jobs `cloud-backend`, `grms-backend`.

If a task from the old image is left in the `low` queue between deploys, a worker with the new
code rejects it as unregistered (`Received unregistered task`). This is harmless.

Check on the next day (there must be no tasks at 00:00 and 03:00):

```bash
docker logs celery-low --since 24h 2>&1 | grep -E "delete_old_logs|aggregate_table_ts_kv|Dedup ts_kv"
```

---

## 6. Step 2. Pilot on one chunk

Goal: check compression on real data, get the ratio and make sure that queries do not
degrade. Do it at night, after the backup ends (section 3).

**1. Enable compression on the table.** This is metadata only, the data is not touched. The settings must
match the migration of step 3 exactly:

```sql
ALTER TABLE shuttle_ts_kv SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'entity_id, key',
    timescaledb.compress_orderby   = 'ts DESC'
);
```

- `segmentby = 'entity_id, key'`: almost all queries filter by device and key (`get_history`,
  `get_history_v2`, `tag_logs`, `gateway_logs`). The values are stored once per batch, and the index of the
  compressed chunk is built on them.
- `orderby = 'ts DESC'`: time ranges and `ORDER BY ts DESC LIMIT n` (`Meta.ordering = ("-ts",)`).
- Together they cover all columns of the PK `(ts, key, entity_id)`, which TimescaleDB requires for
  unique constraints on compressed data (`ON CONFLICT` from mq-async keeps working).

**2. Choose a chunk:** older than 14 days and typical in size. Chunk names differ between environments.
The examples below use `grms`, `_hyper_1_599_chunk` (2026-09-03, ~58 MB heap + ~106 MB indexes). On `cloud`
choose a similar one, not the largest (24 May).

```sql
SELECT chunk_schema || '.' || chunk_name AS chunk, range_start::date
FROM timescaledb_information.chunks
WHERE hypertable_name = 'shuttle_ts_kv' AND range_start::date = '2026-09-03';
```

**3. "Before" queries.** `EXPLAIN (ANALYZE, BUFFERS)` of 3–4 typical queries for that day: the history of one key
of a device, tag logs of a device, gateway logs, a tenant average for one key. These are `SELECT`s only.
Save the timings.

**4. Compress:**

```sql
SELECT compress_chunk('_timescaledb_internal._hyper_1_599_chunk');

SELECT chunk_name,
       pg_size_pretty(before_compression_total_bytes) AS before,
       pg_size_pretty(after_compression_total_bytes)  AS after
FROM chunk_compression_stats('shuttle_ts_kv')
WHERE compression_status = 'Compressed';
```

`before` includes the old bloat. For a fair ratio compare `after` with the live data
(`approx_tuple_len` from `pgstattuple_approx` of this chunk) plus indexes at ~140 bytes per row.

**5. "After" queries.** The same `EXPLAIN (ANALYZE, BUFFERS)`. The plan must have `DecompressChunk`
with a filter on `entity_id`/`key`. The time is comparable or better.

**6. Check writing to a compressed chunk** (imitating a late reading, in a transaction that is rolled back):

```sql
BEGIN;
INSERT INTO shuttle_ts_kv (ts, entity_id, key, long_v)
SELECT ts, entity_id, key, long_v FROM shuttle_ts_kv
WHERE ts >= '2026-09-03' AND ts < '2026-09-04' LIMIT 1
ON CONFLICT DO NOTHING;   -- expect INSERT 0 0, no error
ROLLBACK;
```

**7. Measure the time.** `\timing` of `compress_chunk` gives the duration of compressing one chunk, which is used
to choose `maxchunks_to_compress` (step 3).

**8. `cloud` only: estimate the volume of logs.** Also compress one recent chunk older than 7 days (its logs are not
deleted yet) and compare `after` with a chunk without logs. `grms` has almost no logs, so skip this there.

If something is wrong:

```sql
SELECT decompress_chunk('_timescaledb_internal._hyper_1_599_chunk');
-- and, if compression is abandoned entirely (no compressed chunks left):
ALTER TABLE shuttle_ts_kv SET (timescaledb.compress = false);
```

---

## 7. Step 3. Migration: compression and policy

The migration is created in `stable` with `./manage.py makemigrations shuttle --empty -n tskv_compression`
(after `0028_alter_tskvlatest_entity_and_more`, the number in `dev` is the same) and filled with
`migrations.RunSQL`. Requirements:

- **Enable compression idempotently.** In production it is already enabled in step 2, a repeated `ALTER` with
  compressed chunks present may fail. On other environments the `ALTER` runs for the first time.
- **A policy with a limit of chunks per run** (`maxchunks_to_compress`): the backlog is compressed gradually,
  on any environment.
- **Start time after the backup** (03:00 UTC, adjust by the result of step 0).

```sql
DO $$
BEGIN
    IF NOT (SELECT compression_enabled FROM timescaledb_information.hypertables
            WHERE hypertable_schema = 'public' AND hypertable_name = 'shuttle_ts_kv') THEN
        ALTER TABLE shuttle_ts_kv SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'entity_id, key',
            timescaledb.compress_orderby   = 'ts DESC'
        );
    END IF;
END $$;

SELECT add_compression_policy(
    'shuttle_ts_kv',
    compress_after    => INTERVAL '14 days',
    schedule_interval => INTERVAL '1 day',
    initial_start     => date_trunc('day', now()) + INTERVAL '1 day 3 hours',
    if_not_exists     => true
);

-- Compress at most N chunks per run so the backlog is processed gradually
SELECT alter_job(job_id, config => config || '{"maxchunks_to_compress": 10}')
FROM timescaledb_information.jobs
WHERE proc_name = 'policy_compression' AND hypertable_name = 'shuttle_ts_kv';
```

`reverse_sql`: `SELECT remove_compression_policy('shuttle_ts_kv', if_exists => true);`. Do not include disabling
compression in the reverse migration: with compressed chunks present it fails (rollback: section 11).

The 14-day window: late data and `temp_change` write to uncompressed chunks.

Before the deploy on each environment: step 0 (backup, space, duration of `pg_dump`). Run the migration
locally and in CI (TimescaleDB 2.21): the policy is created, `alter_job` is applied.

Check after the deploy:

```sql
SELECT job_id, schedule_interval, next_start, config
FROM timescaledb_information.jobs WHERE proc_name = 'policy_compression';
```

---

## 8. Step 4. Compressing the backlog

Every night the policy compresses up to `maxchunks_to_compress` chunks older than 14 days, each in its own
transaction. How long this takes:

- `grms`: ~640 chunks, all up to ~60 MB heap + ~110 MB indexes. At 10 per night it is ~2 months, so
  the limit should be raised to 30–50 if the pilot shows that a chunk compresses in seconds to tens of seconds.
- `cloud`: ~370 chunks, some are large (up to 2.8 GB heap in May). At 10 per night it is ~5 weeks.

The oldest chunks are usually small and compress quickly.

Check every morning:

```sql
-- Last run
SELECT job_id, last_run_status, last_run_started_at, last_run_duration, total_failures, next_start
FROM timescaledb_information.job_stats WHERE hypertable_name = 'shuttle_ts_kv';

-- Progress
SELECT compression_status, count(*) FROM chunk_compression_stats('shuttle_ts_kv') GROUP BY 1;
SELECT pg_size_pretty(pg_database_size(current_database()));
```

And in Grafana: API and WebSocket response time, CPU and IO load of the database in the run window, mq-async delays.

If several nights went cleanly and the run fits into the window before morning, raise the limit:

```sql
SELECT alter_job(job_id, config => config || '{"maxchunks_to_compress": 30}')
FROM timescaledb_information.jobs
WHERE proc_name = 'policy_compression' AND hypertable_name = 'shuttle_ts_kv';
```

When the backlog is compressed (only chunks younger than 14 days are left in `Uncompressed`), the limit can stay: in
normal operation the policy compresses one chunk a day.

To speed it up manually (optional, at night, in a session from section 3; one chunk per transaction):

```sql
SELECT format('SELECT compress_chunk(%L);', format('%I.%I', chunk_schema, chunk_name))
FROM timescaledb_information.chunks
WHERE hypertable_name = 'shuttle_ts_kv' AND NOT is_compressed
  AND range_end < now() - INTERVAL '14 days'
ORDER BY range_start
LIMIT 10
\gexec
```

---

## 9. Step 5. Retention

How long to keep the history is a business decision (reports, contracts with hotels, audit). It applies to both
telemetry and logs. If the logs contain personal data of guests, the period has to take that into account too.

First look at what would be deleted (the example is 2 years):

```sql
SELECT show_chunks('shuttle_ts_kv', older_than => INTERVAL '730 days');
```

Then with a migration:

```sql
SELECT add_retention_policy('shuttle_ts_kv', INTERVAL '730 days', if_not_exists => true);
```

`drop_chunks` deletes compressed chunks too. **Irreversible**: the deleted data exists only in backups.

---

## 10. Monitoring

```sql
-- Overall effect
SELECT pg_size_pretty(pg_database_size(current_database()));
SELECT * FROM hypertable_detailed_size('shuttle_ts_kv');
SELECT pg_size_pretty(before_compression_total_bytes) AS before,
       pg_size_pretty(after_compression_total_bytes)  AS after
FROM hypertable_compression_stats('shuttle_ts_kv');

-- Policy health
SELECT job_id, last_run_status, last_successful_finish, total_failures, next_start
FROM timescaledb_information.job_stats WHERE hypertable_name = 'shuttle_ts_kv';

-- Uncompressed chunks older than 15 days (after the backlog is done: should be 0)
SELECT count(*) FROM timescaledb_information.chunks
WHERE hypertable_name = 'shuttle_ts_kv' AND NOT is_compressed AND range_end < now() - INTERVAL '15 days';

-- Log volume for yesterday (watch for growth)
SELECT count(*), pg_size_pretty(sum(pg_column_size(t.*)))
FROM shuttle_ts_kv t JOIN shuttle_ts_kv_dictionary d ON d.key_id = t.key
WHERE d.key LIKE '%\_LOGS' AND t.ts >= date_trunc('day', now()) - INTERVAL '1 day'
  AND t.ts < date_trunc('day', now());
```

Errors of TimescaleDB background jobs go to the Postgres log (`make logs s=postgres`, Loki). Add an alert
on `total_failures > 0` and on the growth of `pg_database_size`.

---

## 11. Rollback

| What to roll back | How | Conditions |
|---|---|---|
| Pause compression | `SELECT alter_job(<job_id>, scheduled => false);` | instant |
| Remove the policy | `SELECT remove_compression_policy('shuttle_ts_kv');` | instant |
| Decompress a chunk | `SELECT decompress_chunk('<chunk>');` | one at a time, at night; space ≈ the uncompressed size of the chunk without bloat |
| Disable compression | decompress **all** chunks, then `ALTER TABLE shuttle_ts_kv SET (timescaledb.compress = false);` | up to ~45 GB of free space |
| Retention | `SELECT remove_retention_policy('shuttle_ts_kv');` | dropped chunks cannot be brought back |
| Tasks of step 1 | bring back the code | only after rewriting them for a narrow window, otherwise timeouts and bloat again |

---

## 12. Limitations once enabled

- **Changes in compressed data.** `INSERT`/`UPDATE`/`DELETE` on a compressed chunk work (including
  `bulk_create(ignore_conflicts=True)` → `ON CONFLICT DO NOTHING`), but the affected batches are decompressed.
  Occasional late readings are fine, mass changes of old data are not. One transaction cannot
  decompress more than `timescaledb.max_tuples_decompressed_per_dml_transaction` rows (100,000 by
  default), otherwise it fails. New code that deletes or edits history (including "clean up the logs")
  has to be written with this in mind.
- **Schema changes.** A nullable column can be added. Changing a column type (as in
  `0026_alter_tskv_str_v_to_textfield.py`), dropping a column or changing `segmentby` is impossible while there are
  compressed chunks: decompress first, then migrate.
- **Indexes.** The hypertable indexes (`pkey`, `entity_id_ts_idx`, `key_ts_idx`, `ts_idx`) apply only to
  uncompressed chunks. After compression the question of dropping `ts_idx`/`key_ts_idx` concerns only the last 14 days.
  Decide by the data of `pg_stat_statements`.
- **Queries on old data without `entity_id`/`key`.** On compressed days a filter by time only decompresses
  all batches in the range. Who actively uses `ts_idx` now (726K scans in 18 days) is unknown:
  if things degrade, look at slow queries in the Postgres log.
- **Backup and restore.** `pg_dump` of a compressed hypertable works. Restore only with
  `timescaledb_pre_restore()` / `timescaledb_post_restore()` and into the same TimescaleDB version. A parallel
  `pg_restore -j` breaks the TimescaleDB catalog: the order that works is in `deploy/scripts/pg-upgrade-18.sh`.
- **Tests.** CI uses TimescaleDB 2.32 (PostgreSQL 18), the policy from the migration is created in the test database too. The background
  workers compress nothing there: the chunks are fresh.
- **The `pgstattuple` extension** was created in production during the analysis. It changes nothing; if you like:
  `DROP EXTENSION pgstattuple;`.
