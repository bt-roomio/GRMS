import asyncio
from datetime import timedelta

import pytest
from channels.db import database_sync_to_async
from django.test import override_settings
from django.utils import timezone

from shuttle.models import TsKv, TsKvDictionary
from shuttle.v2_consumers import ac_efficiency
from shuttle.v2_consumers.ac_efficiency import AcEfficiencyConsumer

# In room 101 of karina's tenant
DEVICE_ID = "47aef21b-6cc9-4ec5-8573-1a6f491940c0"
TAGS = {"AC ON OFF": 1, "AC Setpoint": 22, "Room Temperature": 25}


@pytest.fixture(autouse=True)
def no_cache():
    with override_settings(AC_EFFICIENCY_CACHE_TTL=0):
        yield


@pytest.fixture
async def telemetry():
    """The consumer reads through its own connections, so the rows are committed and deleted by hand."""

    def add():
        ts = timezone.now() - timedelta(hours=5)
        created = []
        for key, value in TAGS.items():
            obj, is_new = TsKvDictionary.objects.get_or_create(key=key)
            if is_new:
                created.append(obj.pk)
            TsKv.objects.bulk_create([TsKv(ts=ts, entity_id=DEVICE_ID, key=obj, dbl_v=value)])
        return ts, created

    def remove(ts, created):
        TsKv.objects.filter(ts=ts, entity_id=DEVICE_ID).delete()
        TsKvDictionary.objects.filter(pk__in=created).delete()

    ts, created = await database_sync_to_async(add)()
    yield
    await database_sync_to_async(remove)(ts, created)


def _frame(action="list_subscribe", request_id="ac1", **query_params):
    return {
        "stream": "ac_efficiency",
        "payload": {
            "action": action,
            "request_id": request_id,
            "query_params": {"only_checked_in": False, **query_params},
        },
    }


async def _receive(comm):
    message = await comm.receive_json_from(timeout=10)
    assert message["stream"] == "ac_efficiency"
    return message["payload"]


async def _receive_complete(comm):
    while (payload := await _receive(comm))["data"]["loading"]:
        pass
    return payload


@pytest.mark.asyncio
@pytest.mark.django_db(serialized_rollback=True)
class TestAcEfficiencyConsumer:
    async def test_partial_results_then_complete(self, ws_connect, karina_token, telemetry):
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame(period="7d"))

        first = await _receive(comm)
        assert first["response_status"] == 200
        assert first["request_id"] == "ac1"
        assert first["data"]["loading"] is True
        assert first["data"]["points"] == []

        data = (await _receive_complete(comm))["data"]
        assert data["progress"] == 100
        assert len(data["points"]) == 56
        assert data["summary"]["room_temp"] == 25
        assert data["summary"]["deviation"] == 3
        assert data["summary"]["rooms"] == 1

    async def test_periodic_update_has_no_partial_results(self, ws_connect, karina_token, telemetry, monkeypatch):
        monkeypatch.setattr(AcEfficiencyConsumer, "update_interval", 0.05)
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame())
        await _receive_complete(comm)

        for _ in range(2):
            assert (await _receive(comm))["data"]["loading"] is False

    async def test_unsubscribe_and_resubscribe(self, ws_connect, karina_token, monkeypatch):
        started, stopped = [], []

        async def endless(query):
            started.append(query.period)
            try:
                await asyncio.sleep(60)
                yield {}
            finally:
                stopped.append(query.period)

        monkeypatch.setattr(ac_efficiency, "iter_ac_efficiency", endless)
        comm = await ws_connect(karina_token)

        async def wait_for(items, count):
            for _ in range(100):
                if len(items) == count:
                    return
                await asyncio.sleep(0.02)
            raise AssertionError(items)

        # A load in progress blocks neither a new subscription nor unsubscribing
        await comm.send_json_to(_frame(period="30d"))
        await wait_for(started, 1)
        await comm.send_json_to(_frame(period="7d"))
        await wait_for(started, 2)
        assert stopped == ["30d"]
        await comm.send_json_to(_frame(action="list_unsubscribe"))
        await wait_for(stopped, 2)
        assert stopped == ["30d", "7d"]

    async def test_invalid_params(self, ws_connect, karina_token):
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame(period="1y"))

        payload = await _receive(comm)
        assert payload["response_status"] == 400
        assert payload["errors"]

    async def test_invalid_params_stop_the_previous_subscription(
        self, ws_connect, karina_token, telemetry, monkeypatch
    ):
        monkeypatch.setattr(AcEfficiencyConsumer, "update_interval", 0.3)
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame())
        await _receive_complete(comm)
        await comm.send_json_to(_frame(period="1y"))

        while (payload := await _receive(comm))["response_status"] == 200:
            pass
        assert payload["response_status"] == 400
        assert await comm.receive_nothing(timeout=1)

    async def test_failure_is_reported(self, ws_connect, karina_token, monkeypatch):
        async def broken(query):
            raise RuntimeError("boom")
            yield

        monkeypatch.setattr(ac_efficiency, "iter_ac_efficiency", broken)
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame())

        payload = await _receive(comm)
        assert payload["response_status"] == 500
        assert payload["errors"]
