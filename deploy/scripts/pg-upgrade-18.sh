#!/usr/bin/env bash
# =============================================================================
# PostgreSQL 16 -> 18 (TimescaleDB 2.21 -> 2.32.2) for the GRMS compose stack.
# =============================================================================
# Logical dump/restore into a new volume. The PostgreSQL 16 volume keeps its data; the only
# change to it is ALTER EXTENSION timescaledb UPDATE to 2.32.2, so a rollback is "point postgres
# back at the old volume on timescale/timescaledb:2.32.2-pg16" (not 2.21.0, see UPGRADE.md).
#
#   scripts/pg-upgrade-18.sh preflight   read-only checks against the running 16 (no downtime)
#   scripts/pg-upgrade-18.sh migrate     downtime: stop writers, dump 16, restore into 18, verify
#   scripts/pg-upgrade-18.sh verify      re-run the checks on 18 against the dump-time snapshot
#
# Run from anywhere on the server, as a user that can use docker. Settings (env):
#   ENV=prod          compose files, as in the Makefile (dev by default)
#   WORK_DIR=...      dump + logs + snapshots (default /var/backups/grms-pg18-upgrade);
#                     needs about the database size free
#   JOBS=4            parallel pg_dump / pg_restore / vacuumdb jobs
#   ASSUME_YES=1      skip the confirmation prompt
#   SKIP_OTHER_DBS=1  go on although the cluster has databases besides POSTGRES_DB (they are
#                     not migrated and stay in the PostgreSQL 16 volume)
#
# A failed migrate can be started again: it picks the PostgreSQL 16 volume up from
# WORK_DIR/old_volume and redoes the dump. If it got as far as creating the 18 volume,
# pass DISCARD_NEW_VOLUME=1 to drop that partial volume.
# =============================================================================
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "$(realpath "$0")")/.." && pwd)"
cd "${DEPLOY_DIR}"

log() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { printf '\n[ERROR] %s\n' "$*" >&2; exit 1; }

ENV="${ENV:-dev}"
WORK_DIR="${WORK_DIR:-/var/backups/grms-pg18-upgrade}"
JOBS="${JOBS:-4}"

TS_VERSION="2.32.2"
OLD_IMAGE="timescale/timescaledb:${TS_VERSION}-pg16"
NEW_IMAGE="timescale/timescaledb:${TS_VERSION}-pg18"
NEW_VOLUME="grms_pg18_data"
NETWORK="roomio_net"
CONTAINER="postgres"        # container_name of the compose service
TMP_OLD="pg16-upgrade"      # temporary container serving the 16 volume during the dump
OLD_DATA_DIR="/var/lib/postgresql/data"
PREFLIGHT_PROBLEMS=0        # set by preflight()

# Everything that talks to Postgres, directly or through pgbouncer.
WRITERS=(backend celery-critical celery-default celery-realtime celery-low celery-beat celery-flower
  mq-async mews-websocket pms-handler mqtt pgbouncer)

if [[ "${ENV}" == "prod" ]]; then
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
else
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.override.yml)
fi

# --- helpers -----------------------------------------------------------------

get_env() {
  grep -m1 "^${1}=" .env | cut -d= -f2- | sed 's/[[:space:]]*#.*//' | tr -d "'\""
}

# The backend image may differ from what compose would pick now: production can run a tag passed
# in the shell (BACKEND_IMAGE_TAG=...) while .env still says another one, and `make up` of the
# stopped services would then recreate them from the wrong image. Sets START_ENV to the prefix
# that keeps the running image, and warns when it cannot be derived.
START_ENV=""
detect_backend_image() {
  local cid running configured
  cid="$("${COMPOSE[@]}" ps -aq backend 2>/dev/null | awk 'NR == 1')"
  [[ -n "${cid}" ]] || return 0
  running="$(docker inspect -f '{{.Config.Image}}' "${cid}")"
  # awk reads to the end: exiting early would SIGPIPE compose (its output is > 64K on production)
  # and fail the pipeline under pipefail.
  configured="$("${COMPOSE[@]}" config 2>/dev/null |
    awk '/^  [A-Za-z0-9_.-]+:$/ {svc = $1} svc == "backend:" && $1 == "image:" && img == "" {img = $2}
         END {print img}')"
  [[ -n "${configured}" && "${running}" != "${configured}" ]] || return 0
  echo "[WARN] backend runs ${running}, but compose would start ${configured}"
  if [[ "${running%:*}" == "${configured%:*}" ]]; then
    START_ENV="BACKEND_IMAGE_TAG=${running##*:} "
    echo "       start the application with ${START_ENV}(printed at the end)"
  else
    echo "       set the image variable to ${running} before starting the application"
  fi
}

[[ -f .env ]] || die "deploy/.env not found"
PG_USER="$(get_env POSTGRES_USER)"
PG_PASSWORD="$(get_env POSTGRES_PASSWORD)"
PG_DB="$(get_env POSTGRES_DB)"
[[ -n "${PG_USER}" && -n "${PG_PASSWORD}" && -n "${PG_DB}" ]] || die "POSTGRES_USER/PASSWORD/DB missing in .env"

# psql inside a container over the local socket (trusted in the official image).
# -X: no psqlrc, required for ALTER EXTENSION timescaledb UPDATE.
psql_in() {
  local container="$1" db="$2"
  shift 2
  docker exec -i "${container}" psql -X -v ON_ERROR_STOP=1 -U "${PG_USER}" -d "${db}" "$@"
}

# pg_dump/pg_restore/pg_dumpall of the 18 image, over the network, with WORK_DIR at /work.
pg_tool() {
  docker run --rm --network "${NETWORK}" -e PGPASSWORD="${PG_PASSWORD}" \
    -v "${WORK_DIR}:/work" "${NEW_IMAGE}" "$@"
}

wait_tcp_ready() {
  # TCP on purpose: during first-time init the entrypoint runs a temporary server
  # on the unix socket only, which must not be mistaken for the real one.
  local container="$1"
  for _ in $(seq 1 120); do
    if docker exec "${container}" pg_isready -q -h 127.0.0.1 -U "${PG_USER}" -d "${PG_DB}" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  die "${container} did not become ready in 240s (docker logs ${container})"
}

# Re-store PG_USER's password (from .env) as a SCRAM hash, over the local socket. The images'
# pg_hba takes scram-sha-256 over TCP, and an md5 hash would lock the dump/restore and the
# application out; md5 and scram pg_hba methods both accept a SCRAM hash.
set_scram_password() {
  docker exec -i "$1" psql -X -v ON_ERROR_STOP=1 -U "${PG_USER}" -d postgres -q \
    -v user="${PG_USER}" -v pw="${PG_PASSWORD}" <<'SQL'
SET password_encryption = 'scram-sha-256';
ALTER ROLE :"user" PASSWORD :'pw';
SQL
}

print_start_command() {
  echo "  ${START_ENV}make up s=\"${WRITERS[*]}\"$([[ "${ENV}" == "prod" ]] && echo " ENV=prod")"
}

confirm() {
  [[ "${ASSUME_YES:-}" == "1" ]] && return 0
  local answer
  read -r -p "$1 Type 'yes' to continue: " answer
  [[ "${answer}" == "yes" ]] || die "aborted"
}

# One line per user table: "schema.table<TAB>rows". Hypertables are counted through
# their root (compressed chunks included); TimescaleDB internals are skipped.
count_rows() {
  psql_in "$1" "${PG_DB}" -At -F $'\t' <<'SQL'
SELECT format('SELECT %L, count(*) FROM %I.%I', n.nspname || '.' || c.relname, n.nspname, c.relname)
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p')
   AND NOT c.relispartition
   AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
   AND n.nspname NOT LIKE '\_timescaledb%'
   AND n.nspname NOT LIKE 'timescaledb\_%'
 ORDER BY 1
\gexec
SQL
}

# Hypertables, TimescaleDB jobs and sequence positions: must match after the restore.
snapshot_meta() {
  psql_in "$1" "${PG_DB}" -At -F $'\t' <<'SQL'
SELECT 'hypertable', hypertable_schema || '.' || hypertable_name, num_chunks, compression_enabled
  FROM timescaledb_information.hypertables ORDER BY 2;
SELECT 'job', proc_schema || '.' || proc_name, coalesce(hypertable_name, '-'), schedule_interval, scheduled
  FROM timescaledb_information.jobs ORDER BY 2, 3;
SELECT 'sequence', schemaname || '.' || sequencename, coalesce(last_value, 0)
  FROM pg_sequences WHERE schemaname NOT LIKE '\_timescaledb%' ORDER BY 2;
SQL
}

# Problems a restore without timescaledb_post_restore() leaves behind (see the
# "invalid INSERT on the root table of hypertable" incident), plus invalid indexes.
health_checks() {
  local container="$1" blockers invalid restoring
  blockers="$(psql_in "${container}" "${PG_DB}" -At -c "
    SELECT count(*) FROM pg_trigger t
      JOIN pg_class c ON c.oid = t.tgrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE t.tgname = 'ts_insert_blocker' AND n.nspname = '_timescaledb_internal';")"
  invalid="$(psql_in "${container}" "${PG_DB}" -At -c "SELECT count(*) FROM pg_index WHERE NOT indisvalid;")"
  restoring="$(psql_in "${container}" "${PG_DB}" -At -c "
    SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase
     WHERE d.datname = current_database() AND array_to_string(s.setconfig, ',') LIKE '%timescaledb.restoring=on%';")"
  echo "ts_insert_blocker on chunks: ${blockers} (expected 0)"
  echo "invalid indexes:             ${invalid} (expected 0)"
  echo "timescaledb.restoring=on:    ${restoring} (expected 0)"
  [[ "${blockers}" == "0" && "${invalid}" == "0" && "${restoring}" == "0" ]]
}

# --- preflight ---------------------------------------------------------------

preflight() {
  local major ts_version old_volume db_size db_bytes work_free docker_root docker_free problems=0

  log "Running container '${CONTAINER}'"
  docker inspect "${CONTAINER}" >/dev/null 2>&1 || die "container '${CONTAINER}' not found"
  major="$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "SHOW server_version_num;")"
  major="${major:0:2}"
  ts_version="$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb';")"
  echo "PostgreSQL major: ${major}, TimescaleDB: ${ts_version}"
  if [[ "${major}" == "18" ]]; then
    echo "Already on PostgreSQL 18: nothing to migrate."
    return 0
  fi
  [[ "${major}" == "16" ]] || die "expected PostgreSQL 16, got ${major}"

  old_volume="$(docker inspect -f "{{range .Mounts}}{{if eq .Destination \"${OLD_DATA_DIR}\"}}{{.Name}}{{end}}{{end}}" "${CONTAINER}")"
  [[ -n "${old_volume}" ]] || die "no volume mounted at ${OLD_DATA_DIR} in '${CONTAINER}'"
  echo "PostgreSQL 16 volume: ${old_volume} (kept for a rollback; TimescaleDB in it gets updated to ${TS_VERSION})"

  log "Databases (only '${PG_DB}' is migrated)"
  psql_in "${CONTAINER}" postgres -c "
    SELECT datname, pg_size_pretty(pg_database_size(datname)) AS size
      FROM pg_database WHERE NOT datistemplate ORDER BY 1;"
  local others
  others="$(psql_in "${CONTAINER}" postgres -At -c "
    SELECT string_agg(datname, ' ') FROM pg_database
     WHERE NOT datistemplate AND datname NOT IN ('postgres', '${PG_DB}');")"
  if [[ -n "${others}" && "${SKIP_OTHER_DBS:-}" == "1" ]]; then
    echo "[INFO] other databases are NOT migrated (SKIP_OTHER_DBS=1), they stay in the 16 volume: ${others}"
  elif [[ -n "${others}" ]]; then
    echo "[WARN] other databases are NOT migrated: ${others}"
    echo "       they would stay in the 16 volume only; SKIP_OTHER_DBS=1 to go on anyway"
    problems=$((problems + 1))
  fi

  # A database restored from an older TimescaleDB's dump keeps that version in the catalog
  # metadata (the restore copies the row, and timescaledb_post_restore() then fails on it).
  # ALTER EXTENSION timescaledb UPDATE refuses such a catalog with "catalog version mismatch",
  # and so would migrate in step 2, in the middle of the downtime.
  log "TimescaleDB catalog version"
  local catalog
  catalog="$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "
    SELECT value FROM _timescaledb_catalog.metadata WHERE key = 'timescaledb_version';")"
  if [[ "${catalog}" != "${ts_version}" ]]; then
    echo "[WARN] the catalog says ${catalog}, the extension is ${ts_version}: ALTER EXTENSION UPDATE would fail."
    echo "       The tables already have the ${ts_version} layout (CREATE EXTENSION made them); only the"
    echo "       version row came from an old dump. Fix it on 16, no downtime needed:"
    echo "       UPDATE _timescaledb_catalog.metadata SET value = '${ts_version}' WHERE key = 'timescaledb_version';"
    problems=$((problems + 1))
  else
    echo "${catalog} (matches the extension)"
  fi

  log "Extensions in ${PG_DB}"
  psql_in "${CONTAINER}" "${PG_DB}" -c "SELECT extname, extversion FROM pg_extension ORDER BY 1;"

  log "Roles (carried over with pg_dumpall --roles-only)"
  psql_in "${CONTAINER}" "${PG_DB}" -c "
    SELECT rolname, rolsuper, rolcanlogin,
           CASE WHEN rolpassword LIKE 'md5%' THEN 'md5 (deprecated in 18)'
                WHEN rolpassword LIKE 'SCRAM%' THEN 'scram' ELSE '-' END AS password
      FROM pg_authid WHERE rolname NOT LIKE 'pg\_%' ORDER BY 1;"
  # The 18 image only accepts scram-sha-256 over TCP. migrate re-stores the bootstrap user's
  # password from .env as SCRAM (set_scram_password); any other login role with an md5 hash would
  # be locked out, so re-set its password on 16 first (password_encryption = scram-sha-256).
  local md5_roles
  md5_roles="$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "
    SELECT string_agg(rolname, ' ') FROM pg_authid
     WHERE rolcanlogin AND rolpassword LIKE 'md5%' AND rolname <> '${PG_USER}';")"
  if [[ -n "${md5_roles}" ]]; then
    echo "[WARN] login roles with md5 passwords would be locked out on 18: ${md5_roles}"
    problems=$((problems + 1))
  fi

  # pg_dump without --create does not carry ALTER DATABASE ... SET or ALTER ROLE ... IN DATABASE,
  # and the new volume starts with an empty postgresql.auto.conf (ALTER SYSTEM). Server settings
  # belong in the compose `command`; anything listed here would be silently dropped.
  log "Settings the dump does not carry over"
  local lost
  lost="$(psql_in "${CONTAINER}" "${PG_DB}" -At -F ' ' -c "
    SELECT 'ALTER DATABASE/ROLE IN DATABASE: ' || d.datname || coalesce(' role ' || r.rolname, '')
           || ' ' || array_to_string(s.setconfig, ', ')
      FROM pg_db_role_setting s
      JOIN pg_database d ON d.oid = s.setdatabase
      LEFT JOIN pg_roles r ON r.oid = s.setrole
    UNION ALL
    SELECT 'ALTER SYSTEM: ' || name || ' = ' || setting
      FROM pg_file_settings WHERE sourcefile LIKE '%postgresql.auto.conf';")"
  if [[ -n "${lost}" ]]; then
    echo "[WARN] not carried over to 18; move them into the compose command or re-apply them after migrate:"
    echo "${lost}"
    problems=$((problems + 1))
  else
    echo "none"
  fi

  log "Backend image"
  detect_backend_image

  log "Hypertables and TimescaleDB jobs"
  psql_in "${CONTAINER}" "${PG_DB}" -c "
    SELECT hypertable_name, num_chunks, compression_enabled FROM timescaledb_information.hypertables ORDER BY 1;"
  psql_in "${CONTAINER}" "${PG_DB}" -c "
    SELECT job_id, proc_name, hypertable_name, schedule_interval, next_start
      FROM timescaledb_information.jobs ORDER BY 1;"

  log "Disk space"
  db_bytes="$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "SELECT pg_database_size(current_database());")"
  db_size="$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "SELECT pg_size_pretty(pg_database_size(current_database()));")"
  mkdir -p "${WORK_DIR}"
  work_free=$(($(df -Pk "${WORK_DIR}" | awk 'NR==2 {print $4}') * 1024))
  docker_root="$(docker info --format '{{.DockerRootDir}}')"
  echo "${PG_DB}: ${db_size}"
  echo "free in ${WORK_DIR} (dump): $((work_free / 1024 / 1024)) MiB"
  if ((work_free < db_bytes)); then
    echo "[WARN] ${WORK_DIR} may be too small for the dump: set WORK_DIR to a bigger disk"
    problems=$((problems + 1))
  fi
  # The docker root is only visible when the daemon runs on this machine.
  if docker_free="$(df -Pk "${docker_root}" 2>/dev/null | awk 'NR==2 {print $4 * 1024}')" && [[ -n "${docker_free}" ]]; then
    echo "free in ${docker_root} (new volume): $((docker_free / 1024 / 1024)) MiB"
    if ((docker_free < db_bytes * 12 / 10)); then
      echo "[WARN] ${docker_root} has less than 1.2 x the database size free for the 18 volume"
      problems=$((problems + 1))
    fi
  else
    echo "[WARN] cannot read free space of the docker root ${docker_root}: check it by hand (needs ~1.2 x ${db_size})"
  fi

  log "Target volume"
  if docker volume inspect "${NEW_VOLUME}" >/dev/null 2>&1; then
    echo "[WARN] ${NEW_VOLUME} already exists (a previous attempt?). Inspect it, then: docker volume rm ${NEW_VOLUME}"
    problems=$((problems + 1))
  else
    echo "${NEW_VOLUME}: not created yet (ok)"
  fi

  log "Pulling images (so the downtime does not wait for them)"
  docker pull -q "${OLD_IMAGE}"
  docker pull -q "${NEW_IMAGE}"

  log "Preflight done: ${problems} warning(s)"
  PREFLIGHT_PROBLEMS="${problems}"
}

# --- migrate -----------------------------------------------------------------

on_migrate_exit() {
  local rc=$?
  ((rc == 0)) && return
  # stderr: the failing command may have had stdout redirected into a file, and so has the trap
  {
    echo
    echo "[FAILED] The application is stopped. PostgreSQL 16 data is intact in volume"
    echo "         $(cat "${WORK_DIR}/old_volume" 2>/dev/null || echo '<see preflight>') (if step 2 ran, its TimescaleDB is ${TS_VERSION}:"
    echo "         roll back with ${OLD_IMAGE}, not 2.21.0). Logs and snapshots: ${WORK_DIR}."
    echo "         Fix the cause and run migrate again (it starts over from that volume; add"
    echo "         DISCARD_NEW_VOLUME=1 if ${NEW_VOLUME} was created), or roll back: UPGRADE.md, Rollback."
  } >&2
}

migrate() {
  local old_volume rc=0 resume=0

  if docker inspect "${CONTAINER}" >/dev/null 2>&1 &&
    [[ "$(docker inspect -f '{{.Config.Image}}' "${CONTAINER}")" != "${NEW_IMAGE}" ]]; then
    [[ "$(psql_in "${CONTAINER}" "${PG_DB}" -At -c "SHOW server_version_num;" | cut -c1-2)" == "16" ]] ||
      die "'${CONTAINER}' is not PostgreSQL 16: nothing to migrate"
    # Called plainly, not as `preflight || ...`: that would switch errexit off inside it.
    preflight
    ((PREFLIGHT_PROBLEMS == 0)) || die "fix the preflight warnings first"
    old_volume="$(docker inspect -f "{{range .Mounts}}{{if eq .Destination \"${OLD_DATA_DIR}\"}}{{.Name}}{{end}}{{end}}" "${CONTAINER}")"
    # A dump left over from a previous attempt would be mixed into this one.
    [[ -e "${WORK_DIR}/db.dump" ]] && die "${WORK_DIR}/db.dump exists: move it away first"
  elif [[ -s "${WORK_DIR}/old_volume" ]]; then
    # A previous run failed after taking the 16 container down: start over from its volume.
    resume=1
    old_volume="$(cat "${WORK_DIR}/old_volume")"
    docker volume inspect "${old_volume}" >/dev/null 2>&1 || die "volume ${old_volume} not found"
    if docker volume inspect "${NEW_VOLUME}" >/dev/null 2>&1 && [[ "${DISCARD_NEW_VOLUME:-}" != "1" ]]; then
      die "${NEW_VOLUME} exists from the failed run. If nothing but this script wrote to it, re-run with DISCARD_NEW_VOLUME=1"
    fi
    echo "Resuming a failed run from PostgreSQL 16 volume ${old_volume}."
    detect_backend_image
  else
    die "no PostgreSQL 16 container '${CONTAINER}' and no ${WORK_DIR}/old_volume from a previous run"
  fi

  echo
  echo "This stops the application (${WRITERS[*]}),"
  echo "dumps ${PG_DB} from ${old_volume} and restores it into ${NEW_VOLUME} on PostgreSQL 18."
  confirm "Downtime starts now."

  mkdir -p "${WORK_DIR}"
  echo "${old_volume}" >"${WORK_DIR}/old_volume"
  trap on_migrate_exit EXIT

  log "1/9 Stopping everything that writes to Postgres"
  "${COMPOSE[@]}" stop "${WRITERS[@]}"

  log "2/9 PostgreSQL 16: TimescaleDB ${TS_VERSION}, background jobs off"
  "${COMPOSE[@]}" rm -sf "${CONTAINER}"
  docker rm -f "${TMP_OLD}" >/dev/null 2>&1 || true
  if ((resume)); then
    if docker volume inspect "${NEW_VOLUME}" >/dev/null 2>&1; then
      docker volume rm "${NEW_VOLUME}" >/dev/null
      echo "dropped the partial ${NEW_VOLUME}"
    fi
    # written by root in the tool container: remove it the same way
    pg_tool rm -rf /work/db.dump
  fi
  # The same flags as the compose service, plus no background workers: a compression job
  # must not run during the dump.
  docker run -d --name "${TMP_OLD}" --network "${NETWORK}" \
    -v "${old_volume}:${OLD_DATA_DIR}" "${OLD_IMAGE}" \
    postgres -c shared_preload_libraries=timescaledb,pg_stat_statements \
    -c timescaledb.max_background_workers=0 >/dev/null
  wait_tcp_ready "${TMP_OLD}"
  # dump and restore must run on the same TimescaleDB version
  local db
  for db in $(psql_in "${TMP_OLD}" postgres -At -c "SELECT datname FROM pg_database WHERE datallowconn ORDER BY 1;"); do
    if [[ "$(psql_in "${TMP_OLD}" "${db}" -At -c "SELECT count(*) FROM pg_extension WHERE extname = 'timescaledb';")" == "1" ]]; then
      echo "ALTER EXTENSION timescaledb UPDATE in ${db}"
      psql_in "${TMP_OLD}" "${db}" -c "ALTER EXTENSION timescaledb UPDATE;"
    fi
  done
  [[ "$(psql_in "${TMP_OLD}" "${PG_DB}" -At -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb';")" == "${TS_VERSION}" ]] ||
    die "TimescaleDB in ${PG_DB} is not ${TS_VERSION} after the update"
  set_scram_password "${TMP_OLD}"

  log "3/9 Snapshot of row counts and TimescaleDB metadata (exact counts: may take a while)"
  count_rows "${TMP_OLD}" >"${WORK_DIR}/counts-16.tsv"
  snapshot_meta "${TMP_OLD}" >"${WORK_DIR}/meta-16.tsv"
  echo "$(wc -l <"${WORK_DIR}/counts-16.tsv") tables counted"

  log "4/9 Dump (pg_dump 18, directory format, ${JOBS} jobs)"
  pg_tool pg_dumpall -h "${TMP_OLD}" -U "${PG_USER}" --roles-only -f /work/roles.sql
  pg_tool pg_dump -h "${TMP_OLD}" -U "${PG_USER}" -d "${PG_DB}" -Fd -j "${JOBS}" -f /work/db.dump \
    2> >(tee "${WORK_DIR}/dump.log" >&2)
  # pg_dump -Fd made the directory as root with mode 0700: read it the same way
  pg_tool du -sh /work/db.dump

  log "5/9 Stopping PostgreSQL 16 (volume ${old_volume} stays as it is)"
  docker stop "${TMP_OLD}" >/dev/null
  docker rm "${TMP_OLD}" >/dev/null

  log "6/9 Starting PostgreSQL 18 on a new volume ${NEW_VOLUME}"
  docker volume create "${NEW_VOLUME}" >/dev/null
  "${COMPOSE[@]}" up -d --no-deps "${CONTAINER}"
  wait_tcp_ready "${CONTAINER}"
  psql_in "${CONTAINER}" "${PG_DB}" -c "CREATE EXTENSION IF NOT EXISTS timescaledb;"
  psql_in "${CONTAINER}" "${PG_DB}" -At -c "SELECT version();"

  log "7/9 Roles"
  # The bootstrap user already exists in the new cluster; the ALTER ROLE lines that follow
  # carry over its attributes and password hash.
  grep -v -x -e "CREATE ROLE ${PG_USER};" -e "CREATE ROLE \"${PG_USER}\";" "${WORK_DIR}/roles.sql" |
    docker exec -i "${CONTAINER}" psql -X -U "${PG_USER}" -d postgres -q 2>&1 | tee "${WORK_DIR}/roles.log"
  # Not ON_ERROR_STOP (a role that already exists is fine), but a failure must not go unnoticed.
  if grep -q "ERROR" "${WORK_DIR}/roles.log"; then
    echo "[WARN] errors while creating the roles (${WORK_DIR}/roles.log): check them after the migration"
  fi
  set_scram_password "${CONTAINER}"

  log "8/9 Restore (timescaledb_pre_restore / pg_restore / timescaledb_post_restore)"
  psql_in "${CONTAINER}" "${PG_DB}" -c "SELECT timescaledb_pre_restore();"
  # A plain parallel restore loads the TimescaleDB catalog tables in any order and trips over
  # their foreign keys (bgw_job/chunk before hypertable). So: schema, then the catalog data
  # serially in dump order (pg_dump already sorted it by those keys), then the rest of the data
  # and the indexes/constraints in parallel.
  pg_tool sh -c '
    set -e
    pg_restore -l --section=pre-data /work/db.dump >/work/restore-1-schema.list
    pg_restore -l --section=data /work/db.dump >/work/data.list
    grep -E " TABLE DATA _timescaledb_(catalog|config) " /work/data.list >/work/restore-2-catalog.list
    grep -v -E " TABLE DATA _timescaledb_(catalog|config) " /work/data.list >/work/restore-3-data.list
    pg_restore -l --section=post-data /work/db.dump >/work/restore-4-indexes.list'
  : >"${WORK_DIR}/restore.log"
  local step jobs
  for step in 1-schema 2-catalog 3-data 4-indexes; do
    jobs="${JOBS}"
    [[ "${step}" == 1-schema || "${step}" == 2-catalog ]] && jobs=1
    echo "pg_restore ${step} (${jobs} job(s))"
    pg_tool pg_restore -h "${CONTAINER}" -U "${PG_USER}" -d "${PG_DB}" -Fd -j "${jobs}" \
      -L "/work/restore-${step}.list" /work/db.dump 2> >(tee -a "${WORK_DIR}/restore.log" >&2) || rc=$?
    ((rc == 0)) || break
  done
  # Always leave restore mode, even after errors, so the database is usable either way.
  psql_in "${CONTAINER}" "${PG_DB}" -c "SELECT timescaledb_post_restore();"
  if ((rc != 0)); then
    echo "[ERROR] pg_restore exited with ${rc}; errors:"
    grep -i "error" "${WORK_DIR}/restore.log" | head -50 || true
    die "restore incomplete: the application stays stopped. Fix and re-run, or roll back (UPGRADE.md)"
  fi
  docker exec "${CONTAINER}" vacuumdb -U "${PG_USER}" -d "${PG_DB}" --analyze-in-stages -j "${JOBS}"

  log "9/9 Verification"
  verify

  trap - EXIT
  log "PostgreSQL 18 is ready. The application is still stopped; start it with:"
  print_start_command
  echo "(they also depend on rabbitmq: if the RabbitMQ upgrade is pending, do it before this command, see UPGRADE.md)"
  echo "PostgreSQL 16 data: volume ${old_volume} (rollback: UPGRADE.md). Dump: ${WORK_DIR}"
}

# --- verify ------------------------------------------------------------------

verify() {
  local failed=0
  [[ -f "${WORK_DIR}/counts-16.tsv" ]] || die "${WORK_DIR}/counts-16.tsv not found (migrate writes it)"

  count_rows "${CONTAINER}" >"${WORK_DIR}/counts-18.tsv"
  snapshot_meta "${CONTAINER}" >"${WORK_DIR}/meta-18.tsv"

  if diff -u "${WORK_DIR}/counts-16.tsv" "${WORK_DIR}/counts-18.tsv"; then
    echo "row counts: $(wc -l <"${WORK_DIR}/counts-18.tsv") tables identical"
  else
    echo "[FAIL] row counts differ (above)"
    failed=1
  fi
  # next_start and similar runtime fields are not in the snapshot, so this is exact.
  if diff -u "${WORK_DIR}/meta-16.tsv" "${WORK_DIR}/meta-18.tsv"; then
    echo "hypertables, jobs, sequences: identical"
  else
    echo "[FAIL] TimescaleDB metadata or sequences differ (above)"
    failed=1
  fi
  health_checks "${CONTAINER}" || failed=1

  ((failed == 0)) || die "verification failed: keep the application stopped (rollback: UPGRADE.md)"
  echo "verification passed"
}

case "${1:-}" in
  preflight)
    preflight
    exit "${PREFLIGHT_PROBLEMS}"
    ;;
  migrate) migrate ;;
  verify) verify ;;
  *)
    sed -n '2,20p' "$0"
    exit 1
    ;;
esac
