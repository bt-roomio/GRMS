import os
import sys

from celery.schedules import crontab

from config.settings.components.base import TIME_ZONE
from config.settings.components.database import DATABASES

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
CELERY_TASK_IGNORE_RESULT = True
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/1")
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True

# Celery closes the database connection before and after every task, whatever CONN_MAX_AGE says, unless this
# is set. With persistent connections (DB_CONN_MAX_AGE) leave closing them to Django: see
# refresh_db_connections in config/celery.py.
if DATABASES["default"]["CONN_MAX_AGE"]:
    CELERY_DB_REUSE_MAX = sys.maxsize

CELERY_BEAT_SCHEDULE = {
    "auto-checkout": {
        "task": "main.tasks.auto_check_out",
        "schedule": crontab(minute="*/5"),
    },
    "auto-block–guest": {
        "task": "main.tasks.auto_block",
        "schedule": 1800.0,
    },
    "sync_device": {
        "task": "access_manager.tasks.sync_device.sync_devices_task",
        "schedule": 300.0,
    },
    "update_db_metrics": {
        "task": "core.tasks.update_db_metrics",
        "schedule": 60.0,
    },
    "mews-sync": {
        "task": "mews.tasks.sync_reservations",
        "schedule": 60.0,
    },
    # "mews-access-tokens": { # TODO: comand not working, bacause need ServiceOrderIds
    #     "task": "mews.tasks.sync_access_tokens",
    #     "schedule": 60.0,
    # },
    "active-attribute-server-scope": {
        "task": "core.tasks.active_attribute_server_scope_task",
        "schedule": 10.0,  # Every 10 seconds
    },
    "flush-expired-tokens": {
        "task": "users.tasks.flush_expired_tokens",
        "schedule": crontab(hour=3, minute=0),  # nightly at 3:00
    },
    "fleet-poll-peers": {
        "task": "fleet.tasks.poll_fleet_peers",
        "schedule": 60.0,
    },
    "evaluate-alarm-rules": {
        "task": "alarms.tasks.evaluate_alarm_rules",
        "schedule": float(os.getenv("ALARMS_EVAL_INTERVAL_SEC", "30")),
    },
    "dispatch-alarm-notifications": {
        "task": "alarms.tasks.dispatch_notifications",
        "schedule": 60.0,
    },
    "purge-alarms": {
        "task": "alarms.tasks.purge_alarms",
        "schedule": crontab(hour=4, minute=30),
    },
    # After the nightly pg_dump and the TimescaleDB compression policy (03:00 UTC)
    "purge-ts-kv-keys": {
        "task": "shuttle.tasks.purge_ts_kv_keys_task",
        "schedule": crontab(hour=5, minute=0),
    },
}
