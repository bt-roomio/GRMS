import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from asgiref.sync import SyncToAsync, async_to_sync
from django.core.cache import caches
from django.test import override_settings
from redis.exceptions import ConnectionError

from rest_framework.exceptions import ValidationError

from core.tests.base import BaseTestCase
from main.models import Device, Guest, Room, RoomType
from shuttle.models import TsKv, TsKvDictionary
from shuttle.serializers.ac_efficiency import AcEfficiencyParams, AcEfficiencySerializer
from shuttle.services import ac_efficiency
from shuttle.services.ac_efficiency import AcEfficiencyQuery, Tags, bucket_edges, iter_ac_efficiency, merge_intervals
from shuttle.utils.demultiplexer import ws_sync_context

TENANT = "28c81921-f78e-4864-87d2-cec674f19d1c"
OTHER_TENANT = "ac73203f-e25f-4baa-a5c7-a4c9585f5bbc"
PROFILE = "be17d30b-9785-4415-bfa5-e7fdaf19e37c"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def isolate_cache(test):
    """Real Redis (the locks need it) under a prefix of its own."""
    prefix = f"ac_efficiency:test:{uuid4()}"
    patcher = patch.object(ac_efficiency, "KEY_PREFIX", prefix)
    patcher.start()
    test.addCleanup(patcher.stop)
    test.addCleanup(caches["default"].delete_pattern, f"{prefix}*")


@override_settings(AC_EFFICIENCY_CACHE_TTL=0, TIME_ZONE="UTC")
class AcEfficiencyTests(BaseTestCase):
    fixtures = (
        "tenant_profile.yaml",
        "tenant.yaml",
        "roles_permissions.yaml",
        "users.yaml",
        "device_profile.yaml",
    )

    def setUp(self):
        self.keys = {
            name: TsKvDictionary.objects.get_or_create(key=key)[0]
            for name, key in {
                "on": "AC ON OFF",
                "setpoint": "AC Setpoint",
                "temp": "Room Temperature",
                "outdoor": "Outdoor Temperature",
            }.items()
        }
        self.type = RoomType.objects.create(title="AC test type", tenant_id=TENANT)
        self.room, self.device = self.add_room("9001", type=self.type)
        patcher = patch.object(ac_efficiency.timezone, "now", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_room(self, number, tenant=TENANT, **fields):
        room = Room.objects.create(number=number, floor="9", block="9", tenant_id=tenant, **fields)
        device = Device.objects.create(
            name=f"ac-{number}", tenant_id=tenant, room=room, device_profile_id=PROFILE, type="Default"
        )
        return room, device

    def send(self, hours_ago, device=None, **values):
        """One telemetry message ``hours_ago`` hours before NOW."""
        TsKv.objects.bulk_create(
            TsKv(
                ts=NOW - timedelta(hours=hours_ago),
                entity_id=(device or self.device).id,
                key=self.keys[name],
                **{"bool_v" if isinstance(value, bool) else "dbl_v": value},
            )
            for name, value in values.items()
        )

    def stay(self, start, end, room=None, **fields):
        fields = {"is_active": False, "tenant_id": TENANT, "check_out_source": Guest.SOURCE.ROOMIO, **fields}
        return Guest.objects.create(
            name="Guest",
            room=room or self.room,
            check_in=NOW - timedelta(hours=start),
            check_out=None if end is None else NOW - timedelta(hours=end),
            **fields,
        )

    def fetch_all(self, **params):
        """Every message of one load."""
        query = AcEfficiencyParams.to_query(params, TENANT)

        async def collect():
            return [AcEfficiencySerializer(result).data async for result in iter_ac_efficiency(query)]

        return async_to_sync(collect)()

    def fetch(self, **params):
        return self.fetch_all(**params)[-1]

    def assert_invalid(self, **params):
        with self.assertRaises(ValidationError):
            AcEfficiencyParams.to_query(params, TENANT)

    def summary(self, **params):
        return self.fetch(**{"only_checked_in": False, **params})["summary"]

    def test_averages_are_weighted_by_time(self):
        self.send(4, on=1, setpoint=22, temp=26)
        self.send(3, temp=23)
        # Polling repeats must not shift the average
        self.send(2.9, temp=23)
        self.send(2.8, temp=23)

        summary = self.summary()

        # 1 h at 26 and 3 h at 23
        self.assertEqual(summary["room_temp"], 23.75)
        self.assertEqual(summary["setpoint"], 22)
        self.assertEqual(summary["deviation"], 1.75)
        self.assertEqual(summary["hours"], 4)
        self.assertEqual(summary["rooms"], 1)
        self.assertIsNone(summary["outdoor_temp"])

    def test_deviation_is_absolute(self):
        self.send(2, on=1, setpoint=22, temp=25)
        self.send(1, temp=19)

        summary = self.summary()

        self.assertEqual(summary["room_temp"], 22)
        self.assertEqual(summary["deviation"], 3)

    def test_only_ac_on(self):
        self.send(4, on=True, setpoint=22, temp=24)
        self.send(2, on=False, temp=30)

        self.assertEqual(self.summary()["hours"], 2)
        self.assertEqual(self.summary()["room_temp"], 24)
        self.assertEqual(self.summary(only_ac_on=False)["hours"], 4)
        self.assertEqual(self.summary(only_ac_on=False)["room_temp"], 27)

    def test_garbage_values_are_skipped(self):
        self.send(4, on=3273, setpoint=22, temp=24)
        self.send(3, on=1, temp=0)
        self.send(2, temp=24)
        self.send(1, setpoint=0)

        self.assertEqual(self.summary()["hours"], 1)

    def test_only_checked_in(self):
        self.send(10, on=1, setpoint=22, temp=24)
        self.stay(8, 6)
        # Shares the room: the common hour counts once
        self.stay(7, 5)
        self.stay(4, 1, is_reservation=True)

        self.assertEqual(self.fetch()["summary"]["hours"], 3)
        self.assertEqual(self.summary()["hours"], 10)

    def test_active_guest_stays_after_planned_check_out(self):
        self.send(10, on=1, setpoint=22, temp=24)
        self.stay(8, 6, is_active=True)

        self.assertEqual(self.fetch()["summary"]["hours"], 8)

    def test_cancelled_reservation_is_not_a_stay(self):
        self.send(10, on=1, setpoint=22, temp=24)
        self.stay(8, 6, check_out_source=None)
        self.assertEqual(self.fetch()["summary"]["hours"], 0)

        self.stay(4, 3, check_out_source=None, check_in_source=Guest.SOURCE.MEWS)
        self.assertEqual(self.fetch()["summary"]["hours"], 1)

    def test_guest_without_check_out(self):
        self.send(10, on=1, setpoint=22, temp=24)
        self.stay(8, None)
        self.assertEqual(self.fetch()["summary"]["hours"], 0)

        self.stay(4, None, is_active=True, check_out_source=None)
        self.assertEqual(self.fetch()["summary"]["hours"], 4)

    def test_silent_device_drops_out(self):
        self.send(100, on=1, setpoint=22, temp=24)
        self.assertEqual(self.summary(period="7d")["hours"], 24)
        self.assertEqual(self.summary()["rooms"], 0)

        # Any of the tags proves that the device is alive; the old values are still valid
        self.send(20, temp=24)
        self.assertEqual(self.summary()["hours"], 20)

    def test_value_set_long_before_the_period(self):
        self.send(24 * 10, on=1, setpoint=21)
        for hours in range(48, 0, -8):
            self.send(hours, temp=23)

        summary = self.summary()

        self.assertEqual(summary["setpoint"], 21)
        # 23 full hours and the one that has just begun
        self.assertEqual(summary["hours"], 23)

    def test_room_filters(self):
        other_room, other = self.add_room("9002")
        self.send(2, on=1, setpoint=22, temp=24)
        self.send(2, device=other, on=1, setpoint=22, temp=28)

        self.assertEqual(self.summary()["room_temp"], 26)
        self.assertEqual(self.summary()["rooms"], 2)
        self.assertEqual(self.summary(room_types=[str(self.type.id)])["room_temp"], 24)
        self.assertEqual(self.summary(rooms=[str(other_room.id)])["room_temp"], 28)
        self.assertEqual(self.summary(excluded_rooms=[str(other_room.id)])["room_temp"], 24)

    def test_tenant_isolation(self):
        foreign_room, foreign = self.add_room("9003", tenant=OTHER_TENANT)
        self.send(2, device=foreign, on=1, setpoint=22, temp=28)

        self.assertEqual(self.summary()["rooms"], 0)
        self.assertEqual(self.summary(rooms=[str(foreign_room.id)])["rooms"], 0)
        self.assert_invalid(outdoor_device=str(foreign.id), outdoor_tag="Outdoor Temperature")

    def test_outdoor(self):
        sensor = Device.objects.create(name="outdoor", tenant_id=TENANT, device_profile_id=PROFILE, type="Default")
        self.send(3, device=sensor, outdoor=10)
        self.send(1, device=sensor, outdoor=16)

        data = self.fetch(outdoor_device=str(sensor.id), outdoor_tag="Outdoor Temperature")

        # Known even when no room matches the filters
        self.assertEqual(data["summary"]["outdoor_temp"], 12)
        self.assertIsNone(data["summary"]["room_temp"])
        self.assertEqual(data["points"][-2]["outdoor_temp"], 16)
        self.assertIsNone(data["points"][0]["outdoor_temp"])

    def test_points(self):
        self.send(2.5, on=1, setpoint=22, temp=24)

        for period, count in (("24h", 24), ("7d", 56), ("30d", 30)):
            data = self.fetch(period=period, only_checked_in=False)
            self.assertEqual(len(data["points"]), count)
            self.assertEqual(data["summary"]["hours"], 2.5)
            self.assertAlmostEqual(sum(point["hours"] for point in data["points"]), 2.5)
        points = self.fetch(only_checked_in=False)["points"]
        self.assertEqual([point["hours"] for point in points[-4:]], [0.5, 1, 1, 0])
        self.assertIsNone(points[0]["room_temp"])

    def test_validation(self):
        room = str(self.room.id)
        self.assert_invalid(period="1y")
        self.assert_invalid(rooms=[room], room_types=[str(self.type.id)])
        self.assert_invalid(setpoint_tag="Room Temperature")
        self.assert_invalid(outdoor_tag="Outdoor Temperature")
        self.assert_invalid(timezone="Mars/Base")
        self.assertEqual(len(self.fetch(timezone="Europe/Athens")["points"]), 24)

    def test_unknown_tags(self):
        self.assertEqual(self.summary(setpoint_tag="No such tag")["rooms"], 0)

    def test_loads_newest_days_first(self):
        for hours in range(24 * 28, 0, -12):
            self.send(hours, on=1, setpoint=22, temp=24)

        results = self.fetch_all(period="30d", only_checked_in=False)

        self.assertEqual((results[0]["progress"], results[0]["points"]), (0, []))
        self.assertIsNone(results[0]["summary"]["room_temp"])
        self.assertEqual([result["loading"] for result in results], [True] * 10 + [False])
        self.assertEqual([len(result["points"]) for result in results], list(range(0, 31, 3)))
        # Portions give the same as one pass, and a point does not change once it is shown
        self.assertEqual(results[-1]["summary"]["hours"], 24 * 28)
        self.assertEqual(results[1]["points"], results[-1]["points"][-3:])

    def test_incomplete_bucket_is_not_shown(self):
        # A local day spans two UTC days: it appears only when both are loaded
        results = self.fetch_all(period="30d", only_checked_in=False, timezone="Europe/Athens")

        self.assertEqual(len(results[1]["points"]), 2)
        self.assertEqual(len(results[-1]["points"]), 30)

    @override_settings(AC_EFFICIENCY_CACHE_TTL=1000)
    def test_cache(self):
        isolate_cache(self)
        room, other = self.add_room("9004")
        self.send(30, on=1, setpoint=22, temp=24)
        self.send(8, temp=24)
        self.send(8, device=other, on=1, setpoint=22, temp=27)
        first = self.fetch(period="7d", only_checked_in=False)

        with patch.object(ac_efficiency, "_fetch_rows") as fetch_rows:
            self.assertEqual(self.fetch(period="7d", only_checked_in=False), first)
            # Other rooms and periods are served from the same entries
            self.assertEqual(self.summary(rooms=[str(room.id)])["room_temp"], 27)
            fetch_rows.assert_not_called()

        # Different tags are different data
        self.assertEqual(self.summary(setpoint_tag="Other setpoint")["rooms"], 0)


@override_settings(AC_EFFICIENCY_CACHE_TTL=1000)
class LoadPortionTests(BaseTestCase):
    DAYS = [0, ac_efficiency.DAY]

    def setUp(self):
        isolate_cache(self)
        self.calls = []
        self.running = self.max_running = 0
        self.mutex = threading.Lock()
        self.duration = 0.2
        patcher = patch.object(ac_efficiency, "_compute_days", self.compute)
        patcher.start()
        self.addCleanup(patcher.stop)

    def compute(self, query, days, now):
        with self.mutex:
            self.calls.append(query.tags.ac_on)
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        time.sleep(self.duration)
        with self.mutex:
            self.running -= 1
        result = {day: {} for day in days}
        for day in days:
            caches["default"].set(ac_efficiency._day_cache_key(query, day), {}, 60)
        return result

    def load(self, tag="on"):
        query = AcEfficiencyQuery(TENANT, Tags(tag, "setpoint", "temp"))
        return ac_efficiency._load_portion(query, self.DAYS, NOW.timestamp())

    def run_async(self, scenario):
        """Run with a pool of threads, as the WebSocket streams do."""

        async def main():
            token = SyncToAsync.thread_sensitive_context.set(ws_sync_context())
            try:
                return await scenario()
            finally:
                SyncToAsync.thread_sensitive_context.reset(token)

        return asyncio.run(main())

    def lock_key(self):
        query = AcEfficiencyQuery(TENANT, Tags("on", "setpoint", "temp"))
        return f"{ac_efficiency._day_cache_key(query, self.DAYS[-1])}:lock"

    def test_cancelled_subscriber_leaves_the_load_to_the_next_one(self):
        async def scenario():
            first = asyncio.create_task(self.load())
            await asyncio.sleep(0.1)
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            self.assertTrue(first.cancelled())
            return await self.load()

        self.assertEqual(self.run_async(scenario), {day: {} for day in self.DAYS})
        self.assertEqual(self.calls, ["on"])
        self.assertNotIn(self.lock_key(), caches["default"])

    def test_parallel_loads_are_limited(self):
        async def scenario():
            await asyncio.gather(*(self.load(f"tag {index}") for index in range(5)))

        self.run_async(scenario)

        self.assertEqual(len(self.calls), 5)
        self.assertEqual(self.max_running, ac_efficiency.MAX_PARALLEL_LOADS)

    def test_lock_is_renewed_during_a_long_load(self):
        self.duration = 1.5

        async def scenario():
            load = asyncio.create_task(self.load())
            await asyncio.sleep(1.2)
            # Another process would still find the lock taken
            self.assertFalse(caches["default"].lock(self.lock_key(), timeout=1).acquire(blocking=False))
            await load

        with (
            patch.object(ac_efficiency, "LOCK_TIMEOUT", 0.6),
            patch.object(ac_efficiency, "LOCK_RENEW_INTERVAL", 0.2),
        ):
            self.run_async(scenario)

        self.assertEqual(self.calls, ["on"])

    def test_waits_for_another_process(self):
        other = caches["default"].lock(self.lock_key(), timeout=30)
        self.assertTrue(other.acquire(blocking=False))
        query = AcEfficiencyQuery(TENANT, Tags("on", "setpoint", "temp"))

        async def scenario():
            load = asyncio.create_task(self.load())
            await asyncio.sleep(0.3)
            for day in self.DAYS:
                caches["default"].set(ac_efficiency._day_cache_key(query, day), {}, 60)
            return await load

        self.assertEqual(self.run_async(scenario), {day: {} for day in self.DAYS})
        self.assertEqual(self.calls, [])
        # The lock of the other process is left alone
        other.release()

    def test_works_without_redis(self):
        with patch.object(caches["default"], "lock", side_effect=ConnectionError):
            self.assertEqual(self.run_async(self.load), {day: {} for day in self.DAYS})
        self.assertEqual(self.calls, ["on"])


class BucketEdgesTests(BaseTestCase):
    @override_settings(AC_EFFICIENCY_CACHE_TTL=3000)
    def test_cache_ttl(self):
        now = NOW.timestamp()
        today = int(now // ac_efficiency.DAY) * ac_efficiency.DAY
        self.assertEqual(ac_efficiency._day_cache_ttl(today, now), 60)
        ttls = {ac_efficiency._day_cache_ttl(today - days * ac_efficiency.DAY, now) for days in range(1, 31)}
        self.assertEqual(len(ttls), 30)
        self.assertTrue(all(3000 <= ttl < 6000 for ttl in ttls))

    def test_days_follow_the_clock_change(self):
        tz = ZoneInfo("Europe/Athens")
        edges = bucket_edges("30d", datetime(2026, 11, 1, 10, tzinfo=UTC), tz)

        self.assertEqual(len(edges), 31)
        self.assertTrue(all(edge.hour == 0 for edge in edges))
        lengths = {
            (b.timestamp() - a.timestamp()) / 3600 for a, b in zip(edges, edges[1:]) if a.day == 25 and a.month == 10
        }
        self.assertEqual(lengths, {25})

    def test_last_bucket_contains_now(self):
        now = datetime(2026, 11, 20, 12, 40, tzinfo=UTC)
        for period in ("24h", "7d", "30d"):
            edges = bucket_edges(period, now, ZoneInfo("Europe/Athens"))
            self.assertTrue(edges[-2] <= now < edges[-1])

    def test_merge_intervals(self):
        self.assertEqual(merge_intervals([(5, 7), (1, 3), (2, 4)]), [(1, 4), (5, 7)])
