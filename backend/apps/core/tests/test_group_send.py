import asyncio
import threading
from unittest.mock import patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from core.utils import group_send
from core.utils.group_send import send_to_groups


class FakeLayer:
    """Records what is sent; raises ``errors`` first, one per call (None lets that call through)."""

    def __init__(self, *errors):
        self.sent = []
        self.loops = []
        self.errors = list(errors)

    async def group_send(self, group, message):
        self.loops.append(asyncio.get_running_loop())
        error = self.errors.pop(0) if self.errors else None
        if error:
            raise error
        self.sent.append((group, message))


@pytest.fixture(autouse=True)
def own_runner():
    """Each test starts without a loop and leaves none behind."""
    with patch.object(group_send, "_local", threading.local()):
        yield
        if getattr(group_send._local, "runner", None):
            group_send._discard_runner()


def test_sends_in_order_over_one_loop():
    layer = FakeLayer()

    send_to_groups(layer, [("a", {"n": 1}), ("b", {"n": 2})])
    send_to_groups(layer, [("c", {"n": 3})])

    assert layer.sent == [("a", {"n": 1}), ("b", {"n": 2}), ("c", {"n": 3})]
    assert len(set(layer.loops)) == 1


def test_nothing_to_send_starts_no_loop():
    send_to_groups(FakeLayer(), [])

    assert not hasattr(group_send._local, "runner")


def test_failure_is_raised_and_the_loop_replaced():
    layer = FakeLayer(ValueError("bad message"))

    with pytest.raises(ValueError):
        send_to_groups(layer, [("a", {})])
    send_to_groups(layer, [("b", {})])

    assert layer.loops[0].is_closed()
    assert layer.sent == [("b", {})]


def test_dead_kept_connection_is_replaced_and_the_rest_sent():
    layer = FakeLayer(None, None, RedisConnectionError("closed by server"))

    send_to_groups(layer, [("a", {})])
    send_to_groups(layer, [("b", {}), ("c", {}), ("d", {})])

    assert [group for group, _ in layer.sent] == ["a", "b", "c", "d"]


def test_redis_down_is_raised():
    layer = FakeLayer(None, RedisConnectionError("refused"), RedisConnectionError("refused"))

    send_to_groups(layer, [("a", {})])
    with pytest.raises(RedisConnectionError):
        send_to_groups(layer, [("b", {})])
    assert len(layer.loops) == 3

    # A new connection that fails is not retried
    layer.errors = [RedisConnectionError("refused")]
    with pytest.raises(RedisConnectionError):
        send_to_groups(layer, [("b", {})])
    assert len(layer.loops) == 4


def test_threads_do_not_share_a_loop():
    layer = FakeLayer()

    def send_from_thread():
        send_to_groups(layer, [("a", {})])
        group_send._discard_runner()

    send_to_groups(layer, [("a", {})])
    thread = threading.Thread(target=send_from_thread)
    thread.start()
    thread.join()

    assert len(set(layer.loops)) == 2
