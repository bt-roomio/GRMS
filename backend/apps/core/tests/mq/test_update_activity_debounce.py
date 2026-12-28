"""Debounce of update_activity_devices_batch (the realtime task run on every device message).

All I/O (Redis attribute cache, AttributeKv/Device managers, WebSocket publish) is mocked, so these
run without a database.
"""

from contextlib import ExitStack, nullcontext
from unittest.mock import MagicMock, patch

from django.test import override_settings

from core.management.mq.handlers import state_device as sd
from core.utils.date import to_datetime
from shuttle.services import state_history

NOW = 1_800_000_000_000  # Unix ms, as lastActivityTime keeps it


def _cache(last_activity_ts, active=True, status=True):
    # active.last_update_ts is hours old: it only moves on an online/offline transition.
    return {
        "d1": {
            "active": {"id": "a1", "bool_v": active, "last_update_ts": 1, "tenant_id": "t1", "status": status},
            "lastActivityTime": {
                "id": "l1",
                "long_v": last_activity_ts,
                "last_update_ts": last_activity_ts,
                "tenant_id": "t1",
            },
        }
    }


def _run(cache, connected=True):
    with ExitStack() as stack:
        stack.enter_context(patch.object(sd.timezone, "now", return_value=to_datetime(NOW)))
        stack.enter_context(patch.object(sd, "get_cached_attributes_batch", return_value=cache))
        stack.enter_context(patch.object(sd, "invalidate_attributes_cache", MagicMock()))
        stack.enter_context(patch.object(sd, "set_cached_attributes", MagicMock()))
        stack.enter_context(patch.object(sd, "_publish_status_batch", MagicMock()))
        stack.enter_context(patch.object(state_history, "record_state_history", MagicMock()))
        stack.enter_context(patch.object(state_history, "transaction", MagicMock(atomic=nullcontext)))
        publish = stack.enter_context(patch.object(sd, "publish_updates_attribute_batch", MagicMock()))
        attr_objs = stack.enter_context(patch.object(sd.AttributeKv, "objects", MagicMock()))
        dev_objs = stack.enter_context(patch.object(sd.Device, "objects", MagicMock()))
        sd.update_activity_devices_batch(["d1"], connected)
    return attr_objs, dev_objs, publish


@override_settings(DEVICE_ACTIVITY_DEBOUNCE_SEC=10)
def test_message_within_window_touches_nothing():
    attr_objs, dev_objs, publish = _run(_cache(last_activity_ts=NOW - 5_000))

    attr_objs.bulk_update.assert_not_called()
    attr_objs.bulk_create.assert_not_called()
    dev_objs.filter.return_value.update.assert_not_called()
    publish.assert_not_called()


@override_settings(DEVICE_ACTIVITY_DEBOUNCE_SEC=10)
def test_message_after_window_writes_last_activity():
    attr_objs, _, publish = _run(_cache(last_activity_ts=NOW - 15_000))

    updated = attr_objs.bulk_update.call_args[0][0]
    assert [a.attribute_key for a in updated] == ["lastActivityTime"]
    assert updated[0].long_v == NOW
    publish.assert_called_once()


@override_settings(DEVICE_ACTIVITY_DEBOUNCE_SEC=10)
def test_offline_device_is_brought_online_within_window():
    """active=False (e.g. set by the inactivity watchdog) must not be debounced."""
    attr_objs, dev_objs, _ = _run(_cache(last_activity_ts=NOW - 1_000, active=False, status=False))

    updated = attr_objs.bulk_update.call_args[0][0]
    assert any(a.attribute_key == "active" and a.bool_v is True for a in updated)
    dev_objs.filter.return_value.update.assert_called_once_with(status=True)


@override_settings(DEVICE_ACTIVITY_DEBOUNCE_SEC=10)
def test_device_status_mismatch_is_not_debounced():
    """active=True but Device.status=False: the status still gets fixed."""
    _, dev_objs, _ = _run(_cache(last_activity_ts=NOW - 1_000, status=False))

    dev_objs.filter.return_value.update.assert_called_once_with(status=True)


@override_settings(DEVICE_ACTIVITY_DEBOUNCE_SEC=0)
def test_zero_window_disables_debounce():
    attr_objs, _, _ = _run(_cache(last_activity_ts=NOW - 1))

    attr_objs.bulk_update.assert_called_once()
