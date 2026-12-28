"""Channel layer broadcasts from sync code that has no event loop of its own (Celery tasks).

``async_to_sync`` starts a new event loop on every call, and channels_redis keeps one connection pool per
loop, so every call also reconnected to Redis. Measured on production: 158 ms of CPU for 16 concurrent
``group_send`` calls, against 14 ms on a loop that stays open.

Code running under an event loop (consumers, mq-async) must await ``group_send`` instead.
"""

import asyncio
import contextvars
import logging
import threading
from collections import deque
from collections.abc import Iterable

from redis.exceptions import ConnectionError as RedisConnectionError

logger = logging.getLogger(__name__)

# One loop per thread: a loop, and the Redis connections bound to it, cannot be shared between threads.
# Created on the first send, i.e. in the Celery child process and not in the parent it is forked from.
_local = threading.local()


def send_to_groups(channel_layer, sends: Iterable[tuple[str, dict]]) -> None:
    """Send every ``(group, message)`` pair, in order, over this thread's persistent event loop."""
    pending = deque(sends)
    if not pending:
        return

    reused = getattr(_local, "runner", None) is not None
    try:
        _run(channel_layer, pending)
    except RedisConnectionError:
        if not reused:
            raise
        # The kept connection was dead, e.g. Redis has restarted since the last send. The loop is already
        # discarded, so what is left goes over a new connection.
        _run(channel_layer, pending)


def _run(channel_layer, pending: deque[tuple[str, dict]]) -> None:
    runner = getattr(_local, "runner", None)
    if runner is None:
        # An explicit factory keeps the runner from installing its loop as the thread's current one.
        runner = _local.runner = asyncio.Runner(loop_factory=asyncio.new_event_loop)

    try:
        # The runner would otherwise reuse the context of its first call, with that task's log context.
        runner.run(_send_all(channel_layer, pending), context=contextvars.copy_context())
    except BaseException:
        # Interrupted halfway (e.g. SoftTimeLimitExceeded) or Redis failed: don't reuse the loop.
        _discard_runner()
        raise


async def _send_all(channel_layer, pending: deque[tuple[str, dict]]) -> None:
    # One by one on purpose: concurrent sends would each hold a Redis connection of their own.
    while pending:
        group, message = pending[0]
        await channel_layer.group_send(group, message)
        pending.popleft()


def _discard_runner() -> None:
    runner, _local.runner = _local.runner, None
    try:
        runner.close()
    except Exception as exc:
        logger.warning("Failed to close the group_send event loop: %s", exc)
