"""Liveness probe for Celery workers.

The consumer touches HEARTBEAT_FILE every HEARTBEAT_INTERVAL seconds from its event loop. The timer runs only
while the consumer is connected to the broker: it is cancelled when the consumer stops or restarts after a lost
connection, and nothing fires while the loop is stuck, so the file goes stale in all of these cases.

The Docker healthcheck (deploy/docker-compose.yml) just compares the file's mtime with the clock. It replaces
`celery inspect ping`, which booted Django and Celery on every run (~2.7 s CPU every 30 s per worker).
"""

import logging
from pathlib import Path

from celery import bootsteps
from celery.worker.consumer.connection import Connection

logger = logging.getLogger(__name__)

# Keep in sync with the healthcheck in deploy/docker-compose.yml.
HEARTBEAT_FILE = Path("/tmp/celery_worker_heartbeat")
HEARTBEAT_INTERVAL = 10.0


class LivenessProbe(bootsteps.StartStopStep):
    requires = (Connection,)

    def __init__(self, c, **kwargs):
        self.tref = None
        super().__init__(c, **kwargs)

    def start(self, c):
        self.beat()
        self.tref = c.timer.call_repeatedly(HEARTBEAT_INTERVAL, self.beat, priority=10)

    def stop(self, c):
        if self.tref is not None:
            self.tref.cancel()
            self.tref = None

    def shutdown(self, c):
        self.stop(c)
        HEARTBEAT_FILE.unlink(missing_ok=True)

    @staticmethod
    def beat():
        try:
            HEARTBEAT_FILE.touch()
        except OSError as exc:
            logger.warning("Cannot touch the worker heartbeat file %s: %s", HEARTBEAT_FILE, exc)
