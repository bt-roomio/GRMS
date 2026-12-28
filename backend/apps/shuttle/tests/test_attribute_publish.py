"""Attribute broadcasts: only real changes, one message per tenant group (Redis is mocked)."""

import json
from unittest.mock import patch

import pytest

from shuttle.services.attribute_kv import changed_attribute_sends
from shuttle.utils import has_changed_and_update as h


@pytest.fixture
def redis():
    store = {}

    def save(key, value, ex=None):
        store[key] = value

    with (
        patch.object(h.redis_client, "get", side_effect=store.get),
        patch.object(h.redis_client, "set", side_effect=save),
    ):
        yield store


def _update(entity, value, key="fw"):
    return {"entity": entity, "key_name": key, "scope": "CLIENT_SCOPE", "value": value}


@pytest.mark.parametrize("value", ["1.2.3", 21.5, 1_800_000_000_000, True, None, {"a": [1]}])
def test_unchanged_value_is_not_sent_again(redis, value):
    redis["attribute_kv:d1"] = json.dumps({"CLIENT_SCOPE:fw": value})

    assert h.has_changed_attrs("d1", [_update("d1", value)]) == []


def test_changed_value_is_sent_and_remembered(redis):
    redis["attribute_kv:d1"] = json.dumps({"CLIENT_SCOPE:fw": "1.2.3"})
    update = _update("d1", "1.2.4")

    assert h.has_changed_attrs("d1", [update]) == [update]
    assert h.has_changed_attrs("d1", [update]) == []


def test_one_message_per_tenant_group(redis):
    redis["attribute_kv:d4"] = json.dumps({"CLIENT_SCOPE:fw": "same"})
    d1, d2, d3 = _update("d1", "a"), _update("d2", "b"), _update("d3", "c")

    sends = changed_attribute_sends({"d1_t1": [d1], "d2_t1": [d2], "d3_t2": [d3], "d4_t3": [_update("d4", "same")]})

    assert sends == [
        ("attribute_kv_updates_t1", {"type": "get_latest_activity", "updates": [d1, d2]}),
        ("emergency_status_t1", {"type": "get_latest_activity", "updates": [d1, d2]}),
        ("attribute_kv_updates_t2", {"type": "get_latest_activity", "updates": [d3]}),
        ("emergency_status_t2", {"type": "get_latest_activity", "updates": [d3]}),
    ]
