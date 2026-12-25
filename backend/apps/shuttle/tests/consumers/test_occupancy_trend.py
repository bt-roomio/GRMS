import pytest

from shuttle.v2_consumers import occupancy_trend
from shuttle.v2_consumers.occupancy_trend import OccupancyTrendConsumer


def _frame(action="list_subscribe", **query_params):
    return {
        "stream": "occupancy_trend",
        "payload": {"action": action, "request_id": "occ1", "query_params": query_params},
    }


async def _receive(comm):
    message = await comm.receive_json_from(timeout=10)
    assert message["stream"] == "occupancy_trend"
    return message["payload"]


@pytest.mark.asyncio
@pytest.mark.django_db(serialized_rollback=True)
class TestOccupancyTrendConsumer:
    async def test_subscribe_update_and_unsubscribe(self, ws_connect, karina_token, monkeypatch):
        monkeypatch.setattr(OccupancyTrendConsumer, "update_interval", 0.3)
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame(period="7d"))

        for _ in range(2):
            payload = await _receive(comm)
            assert payload["response_status"] == 200
            assert payload["request_id"] == "occ1"
            assert len(payload["data"]["points"]) == 7

        await comm.send_json_to(_frame(action="list_unsubscribe"))
        # An update may have been on its way
        while not await comm.receive_nothing(timeout=1):
            await _receive(comm)

    async def test_invalid_params(self, ws_connect, karina_token):
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame(period="1y"))

        payload = await _receive(comm)
        assert payload["response_status"] == 400
        assert payload["errors"]

    async def test_failure_is_reported(self, ws_connect, karina_token, monkeypatch):
        def broken(query):
            raise RuntimeError("boom")

        monkeypatch.setattr(occupancy_trend, "get_occupancy_trend", broken)
        comm = await ws_connect(karina_token)
        await comm.send_json_to(_frame())

        payload = await _receive(comm)
        assert payload["response_status"] == 500
        assert payload["errors"]
