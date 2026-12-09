#!/usr/bin/env bash
# =============================================================================
# RabbitMQ 3.13 -> 4.4 for the GRMS compose stack (blue-green on one host).
# =============================================================================
# In place, 3.13 would need 4.0 -> 4.2 -> 4.4 with feature flags enabled at every
# step. A single node with short-lived messages is simpler to move: drain the queues,
# export the definitions (vhosts, users, permissions, queues, exchanges, bindings,
# policies), start 4.4 on a new volume and import them. The 3.13 volume is not
# touched, so a rollback is "point rabbitmq back at it" (UPGRADE.md).
#
#   scripts/rabbitmq-upgrade-4.sh preflight   read-only checks against the running 3.13
#   scripts/rabbitmq-upgrade-4.sh migrate     downtime: stop producers, drain, move, verify
#   scripts/rabbitmq-upgrade-4.sh verify      re-run the checks on 4.x against the 3.13 snapshot
#
# Settings (env):
#   ENV=prod             compose files, as in the Makefile (dev by default)
#   WORK_DIR=...         definitions + snapshots (default /var/backups/grms-rabbitmq4-upgrade)
#   DRAIN_TIMEOUT=300    seconds to wait for consumed queues to empty
#   ASSUME_YES=1         skip the confirmation prompts
# =============================================================================
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "$(realpath "$0")")/.." && pwd)"
cd "${DEPLOY_DIR}"

log() { printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { printf '\n[ERROR] %s\n' "$*" >&2; exit 1; }

ENV="${ENV:-dev}"
WORK_DIR="${WORK_DIR:-/var/backups/grms-rabbitmq4-upgrade}"
DRAIN_TIMEOUT="${DRAIN_TIMEOUT:-300}"

NEW_IMAGE="rabbitmq:4.4.1-management"
NEW_VOLUME="grms_rabbitmq4_data"
CONTAINER="rabbitmq"
DATA_DIR="/var/lib/rabbitmq"
DEFS_IN_CONTAINER="/tmp/grms-definitions.json"
PREFLIGHT_PROBLEMS=0        # set by preflight()

# Publish to RabbitMQ (devices via mqtt-broker, Django/Celery commands to devices).
PRODUCERS=(mqtt backend celery-critical celery-default celery-realtime celery-low celery-beat celery-flower
  mews-websocket)
# Consume from RabbitMQ: kept running until the queues are drained.
CONSUMERS=(mq-async pms-handler)

if [[ "${ENV}" == "prod" ]]; then
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)
else
  COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.override.yml)
fi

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

print_start_command() {
  echo "  ${START_ENV}make up s=\"${PRODUCERS[*]} ${CONSUMERS[*]}\"$([[ "${ENV}" == "prod" ]] && echo " ENV=prod")"
}

confirm() {
  [[ "${ASSUME_YES:-}" == "1" ]] && return 0
  local answer
  read -r -p "$1 Type 'yes' to continue: " answer
  [[ "${answer}" == "yes" ]] || die "aborted"
}

# -s: no banners, no table headers, tab-separated columns.
ctl() { docker exec "${CONTAINER}" rabbitmqctl -s "$@"; }

vhosts() { ctl list_vhosts name; }

# Durable topology that the definitions carry over: every line must still be there after
# the import. Server-named, exclusive and transient queues are recreated by their clients.
# list_users / list_policies / list_permissions take no column arguments; policies are
# compared by name, as the definition JSON may be printed differently by 4.x.
snapshot_topology() {
  local vh
  {
    ctl list_users | awk -F'\t' 'NF {print "user\t" $1}'
    for vh in $(vhosts); do
      printf 'vhost\t%s\n' "${vh}"
      ctl list_queues -p "${vh}" name durable | awk -F'\t' -v vh="${vh}" '$2 == "true" {print "queue\t" vh "\t" $1}'
      ctl list_exchanges -p "${vh}" name type durable |
        awk -F'\t' -v vh="${vh}" '$3 == "true" && $1 != "" && $1 !~ /^amq\./ {print "exchange\t" vh "\t" $1 "\t" $2}'
      ctl list_bindings -p "${vh}" source_name destination_name destination_kind routing_key |
        awk -F'\t' -v vh="${vh}" '$1 != "" {print "binding\t" vh "\t" $0}'
      ctl list_policies -p "${vh}" | awk -F'\t' 'NF >= 2 {print "policy\t" $1 "\t" $2}'
      ctl list_permissions -p "${vh}" | awk -F'\t' -v vh="${vh}" 'NF {print "permission\t" vh "\t" $0}'
    done
  } | LC_ALL=C sort -u
}

wait_ready() {
  for _ in $(seq 1 90); do
    if docker exec "${CONTAINER}" rabbitmq-diagnostics -q check_running >/dev/null 2>&1 &&
      docker exec "${CONTAINER}" rabbitmq-diagnostics -q check_port_connectivity >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  die "${CONTAINER} did not become ready in 180s (docker logs ${CONTAINER})"
}

# --- preflight ---------------------------------------------------------------

# Sets PREFLIGHT_PROBLEMS to the number of blocking problems; informational findings do not
# count. Call it plainly (not `preflight || ...`, which switches errexit off inside it).
preflight() {
  local version old_volume vh problems=0 rows queues policies

  log "Running container '${CONTAINER}'"
  docker inspect "${CONTAINER}" >/dev/null 2>&1 || die "container '${CONTAINER}' not found"
  version="$(docker exec "${CONTAINER}" rabbitmq-diagnostics -s server_version)"
  echo "RabbitMQ ${version}"
  if [[ "${version}" == 4.* ]]; then
    echo "Already on RabbitMQ 4: nothing to migrate."
    return 0
  fi
  [[ "${version}" == 3.13.* ]] || die "expected 3.13.x, got ${version}"
  old_volume="$(docker inspect -f "{{range .Mounts}}{{if eq .Destination \"${DATA_DIR}\"}}{{.Name}}{{end}}{{end}}" "${CONTAINER}")"
  [[ -n "${old_volume}" ]] || die "no volume mounted at ${DATA_DIR} in '${CONTAINER}'"
  echo "3.13 volume: ${old_volume} (kept untouched for a rollback)"

  log "Enabled plugins (the 4.4 image enables management + prometheus itself)"
  docker exec "${CONTAINER}" rabbitmq-plugins list -e -m

  log "Users and connected clients (user, peer host)"
  ctl list_users
  ctl list_connections user peer_host

  for vh in $(vhosts); do
    log "vhost ${vh}: queues (name durable auto_delete exclusive messages consumers arguments)"
    queues="$(ctl list_queues -p "${vh}" name durable auto_delete exclusive messages consumers arguments)"
    echo "${queues}"

    # Removed in 4.3 (CQv1): a client declaring them fails, the permits cannot help.
    # (grep on the captured output: a rabbitmqctl failure must not pass as "no match")
    rows="$(grep -E 'x-queue-mode|"x-queue-version",1' <<<"${queues}" || true)"
    if [[ -n "${rows}" ]]; then
      echo "[BLOCKER] queues with x-queue-mode / x-queue-version=1 (rejected by 4.3+); fix the declaring client:"
      echo "${rows}"
      problems=$((problems + 1))
    fi
    rows="$(awk -F'\t' '$2 == "false" && $4 == "false" {print $1 "\t" $2 "\t" $4}' <<<"${queues}")"
    if [[ -n "${rows}" ]]; then
      echo "[INFO] transient non-exclusive queues (deprecated, allowed by rabbitmq/20-grms.conf):"
      echo "${rows}"
    fi

    log "vhost ${vh}: policies (vhost name pattern apply-to definition priority)"
    policies="$(ctl list_policies -p "${vh}")"
    echo "${policies}"
    # Mirroring and lazy/CQv1 policy keys were removed in 4.0 / 4.3: the import rejects them.
    rows="$(grep -E '"ha-|"queue-mode"|"queue-version"' <<<"${policies}" || true)"
    if [[ -n "${rows}" ]]; then
      echo "[BLOCKER] policies with ha-* / queue-mode / queue-version keys; remove those keys on 3.13 first:"
      echo "${rows}"
      problems=$((problems + 1))
    fi

    # Federation upstreams / shovels are carried over by the definitions, but their plugins
    # are not enabled by the 4.4 image: enable them before starting the producers.
    rows="$(ctl list_parameters -p "${vh}" | awk -F'\t' 'NF')"
    if [[ -n "${rows}" ]]; then
      echo "[INFO] runtime parameters (component name value): enable the matching plugin on 4.4"
      echo "${rows}"
    fi
  done

  log "Channels with a global prefetch (global QoS, deprecated)"
  rows="$(ctl list_channels connection global_prefetch_count | awk -F'\t' '$2 > 0')"
  if [[ -n "${rows}" ]]; then
    echo "[INFO] used, allowed by rabbitmq/20-grms.conf:"
    echo "${rows}"
  else
    echo "none: deprecated_features.permit.global_qos can go once the queues above show no transient ones either"
  fi

  log "Backend image"
  detect_backend_image

  log "Target volume"
  if docker volume inspect "${NEW_VOLUME}" >/dev/null 2>&1; then
    echo "[BLOCKER] ${NEW_VOLUME} already exists (a previous attempt?). Inspect it, then: docker volume rm ${NEW_VOLUME}"
    problems=$((problems + 1))
  else
    echo "${NEW_VOLUME}: not created yet (ok)"
  fi

  log "Pulling ${NEW_IMAGE}"
  docker pull -q "${NEW_IMAGE}"

  log "Preflight done: ${problems} blocking problem(s)"
  PREFLIGHT_PROBLEMS="${problems}"
}

# --- migrate -----------------------------------------------------------------

# "vhost<TAB>queue<TAB>messages<TAB>consumers" for every queue of every vhost.
queue_rows() {
  local vh
  for vh in $(vhosts); do
    ctl list_queues -p "${vh}" name messages consumers | awk -F'\t' -v vh="${vh}" 'NF {print vh "\t" $0}'
  done
}

drain() {
  local deadline=$((SECONDS + DRAIN_TIMEOUT)) busy stranded
  while :; do
    busy="$(queue_rows | awk -F'\t' '$3 > 0 && $4 > 0')"
    [[ -z "${busy}" ]] && break
    if ((SECONDS >= deadline)); then
      echo "[WARN] still not empty after ${DRAIN_TIMEOUT}s:"
      echo "${busy}"
      break
    fi
    echo "draining (vhost, queue, messages, consumers):"
    echo "${busy}"
    sleep 5
  done
  stranded="$(queue_rows | awk -F'\t' '$3 > 0')"
  if [[ -n "${stranded}" ]]; then
    echo
    echo "Queues that still hold messages (vhost, queue, messages, consumers). They are NOT moved;"
    echo "they stay in the 3.13 volume. Queues with 0 consumers belong to a stopped service"
    echo "(e.g. fromGRMS -> mqtt-broker: commands for devices sent during the window):"
    echo "${stranded}"
    [[ "${ASSUME_YES:-}" == "1" ]] && echo "[WARN] ASSUME_YES=1: going on without these messages"
    confirm "Continue without these messages?"
  else
    echo "all queues are empty"
  fi
}

on_migrate_exit() {
  local rc=$?
  ((rc == 0)) && return
  # stderr: the failing command may have had stdout redirected into a file, and so has the trap
  {
    echo
    echo "[FAILED] Producers are stopped. The 3.13 data is untouched in volume"
    echo "         $(cat "${WORK_DIR}/old_volume" 2>/dev/null || echo '<see preflight>'); files: ${WORK_DIR}."
    echo "         If 3.13 is still running, fix the cause and run migrate again. Otherwise roll back"
    echo "         (UPGRADE.md, Rollback), drop the ${NEW_VOLUME} volume if it was created, then re-run."
  } >&2
}

migrate() {
  local old_volume

  [[ "$(docker exec "${CONTAINER}" rabbitmq-diagnostics -s server_version)" == 3.13.* ]] ||
    die "'${CONTAINER}' is not RabbitMQ 3.13: nothing to migrate"
  preflight
  ((PREFLIGHT_PROBLEMS == 0)) || die "fix the blocking problems first"
  old_volume="$(docker inspect -f "{{range .Mounts}}{{if eq .Destination \"${DATA_DIR}\"}}{{.Name}}{{end}}{{end}}" "${CONTAINER}")"

  echo
  echo "This stops the producers (${PRODUCERS[*]}), drains the queues through"
  echo "${CONSUMERS[*]}, and moves the definitions from ${old_volume} to ${NEW_VOLUME} on ${NEW_IMAGE}."
  confirm "Downtime starts now."

  mkdir -p "${WORK_DIR}"
  echo "${old_volume}" >"${WORK_DIR}/old_volume"
  trap on_migrate_exit EXIT

  log "1/6 Stopping producers"
  "${COMPOSE[@]}" stop "${PRODUCERS[@]}"

  log "2/6 Draining queues (up to ${DRAIN_TIMEOUT}s)"
  drain

  log "3/6 Exporting definitions and topology snapshot"
  "${COMPOSE[@]}" stop "${CONSUMERS[@]}"
  snapshot_topology >"${WORK_DIR}/topology-3.tsv"
  docker exec "${CONTAINER}" rabbitmq-plugins list -e -m | sort >"${WORK_DIR}/plugins-3.txt"
  docker exec "${CONTAINER}" rabbitmqctl -q export_definitions "${DEFS_IN_CONTAINER}"
  docker cp "${CONTAINER}:${DEFS_IN_CONTAINER}" "${WORK_DIR}/definitions.json"
  echo "$(wc -c <"${WORK_DIR}/definitions.json") bytes, $(wc -l <"${WORK_DIR}/topology-3.tsv") topology lines"

  log "4/6 Stopping 3.13 (volume ${old_volume} stays as it is)"
  "${COMPOSE[@]}" stop "${CONTAINER}"
  "${COMPOSE[@]}" rm -f "${CONTAINER}"

  log "5/6 Starting ${NEW_IMAGE} on a new volume ${NEW_VOLUME} and importing the definitions"
  docker volume create "${NEW_VOLUME}" >/dev/null
  "${COMPOSE[@]}" up -d --no-deps "${CONTAINER}"
  wait_ready
  docker exec "${CONTAINER}" rabbitmq-diagnostics -s server_version
  docker cp "${WORK_DIR}/definitions.json" "${CONTAINER}:${DEFS_IN_CONTAINER}"
  docker exec "${CONTAINER}" rabbitmqctl -q import_definitions "${DEFS_IN_CONTAINER}"

  log "6/6 Verification"
  verify

  trap - EXIT
  log "RabbitMQ 4 is ready. Start the application with:"
  print_start_command
  echo "(they also depend on postgres: if the PostgreSQL upgrade is pending, do it before this command, see UPGRADE.md)"
  echo "Then check that mq-async/pms-handler/mqtt-broker reconnect: make logs s=mq-async"
  echo "3.13 data: volume ${old_volume} (rollback: UPGRADE.md). Definitions: ${WORK_DIR}"
}

# --- verify ------------------------------------------------------------------

verify() {
  [[ -f "${WORK_DIR}/topology-3.tsv" ]] || die "${WORK_DIR}/topology-3.tsv not found (migrate writes it)"
  snapshot_topology >"${WORK_DIR}/topology-4.tsv"
  docker exec "${CONTAINER}" rabbitmq-plugins list -e -m | sort >"${WORK_DIR}/plugins-4.txt"
  local missing extra
  # topology files are LC_ALL=C sorted by snapshot_topology, as comm needs
  missing="$(LC_ALL=C comm -23 "${WORK_DIR}/topology-3.tsv" "${WORK_DIR}/topology-4.tsv")"
  extra="$(LC_ALL=C comm -13 "${WORK_DIR}/topology-3.tsv" "${WORK_DIR}/topology-4.tsv")"
  if [[ -n "${extra}" ]]; then
    echo "[WARN] present on 4.4 only (e.g. a default 'guest' user: delete it with rabbitmqctl delete_user guest):"
    echo "${extra}"
  fi
  if [[ -n "${missing}" ]]; then
    echo "${missing}"
    die "the lines above did not make it to 4.4: keep the producers stopped and check"
  fi
  echo "users, vhosts, durable queues/exchanges, bindings, policies, permissions: all carried over"
  if ! diff -u "${WORK_DIR}/plugins-3.txt" "${WORK_DIR}/plugins-4.txt"; then
    echo "[WARN] enabled plugins differ (above): enable the missing ones if something relied on them"
  fi
  docker exec "${CONTAINER}" rabbitmq-diagnostics -q check_if_any_deprecated_features_are_used || true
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
