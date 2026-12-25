from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.test import override_settings
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from core.tests.base import BaseTestCase
from main.models import Device, Room, RoomType
from shuttle.models import TsKv, TsKvDictionary, TsKvLatest
from shuttle.serializers.occupancy_trend import OccupancyTrendParams, OccupancyTrendSerializer
from shuttle.services.occupancy_trend import OccupancyTrendQuery, compute_occupancy_trend, get_last_night

TENANT = "28c81921-f78e-4864-87d2-cec674f19d1c"
OTHER_TENANT = "ac73203f-e25f-4baa-a5c7-a4c9585f5bbc"
PROFILE = "be17d30b-9785-4415-bfa5-e7fdaf19e37c"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


@override_settings(TIME_ZONE="UTC")
class OccupancyTrendTests(BaseTestCase):
    fixtures = (
        "tenant_profile.yaml",
        "tenant.yaml",
        "roles_permissions.yaml",
        "users.yaml",
        "device_profile.yaml",
    )

    def setUp(self):
        # The session fixtures of the app bring rooms of their own
        Room.objects.filter(tenant_id=TENANT).update(active=False)
        self.key = TsKvDictionary.objects.get_or_create(key="Occupancy State")[0]
        self.type = RoomType.objects.create(title="Deluxe", tenant_id=TENANT)
        self.room, self.device = self.add_room("9001", type=self.type)

    def add_room(self, number, tenant=TENANT, **fields):
        room = Room.objects.create(number=number, floor="9", block="9", tenant_id=tenant, **fields)
        return room, self.add_device(room, f"occupancy-{number}")

    def add_device(self, room, name):
        return Device.objects.create(
            name=name, tenant_id=room.tenant_id, room=room, device_profile_id=PROFILE, type="Default"
        )

    def send(self, day, hour, value, device=None, minute=0):
        """One message on ``day`` of November, UTC."""
        device = device or self.device
        ts = datetime(2026, 11, day, hour, minute, tzinfo=UTC)
        field = "bool_v" if isinstance(value, bool) else "long_v"
        TsKv.objects.bulk_create([TsKv(ts=ts, entity=device, key=self.key, **{field: value})])
        TsKvLatest.objects.update_or_create(entity=device, key=self.key, defaults={"ts": ts, field: value})

    def trend(self, now=NOW, **params):
        return compute_occupancy_trend(OccupancyTrendQuery(**{"tenant_id": TENANT, "period": "7d", **params}), now)

    def amounts(self, **params):
        """Nights of 13-19 November by default."""
        return [point["amount"] for point in self.trend(**params)["points"]]

    def test_night_counts_from_an_hour_inside(self):
        self.send(14, 12, 0)
        # 59 minutes, then exactly an hour in two parts on both sides of midnight
        self.send(15, 22, 1)
        self.send(15, 22, 0, minute=59)
        self.send(16, 23, 1, minute=30)
        self.send(17, 0, 0)
        self.send(17, 5, 1)
        self.send(17, 5, 0, minute=30)

        result = self.trend()

        self.assertEqual((result["date_from"], result["date_to"]), (date(2026, 11, 13), date(2026, 11, 19)))
        self.assertEqual([p["amount"] for p in result["points"]], [None, 0, 0, 1, 0, 0, 0])
        self.assertEqual([p["percent"] for p in result["points"]], [None, 0, 0, 100, 0, 0, 0])

    def test_daytime_presence_does_not_count(self):
        self.send(14, 6, 1)
        self.send(14, 22, 0)
        self.assertEqual(self.amounts(), [None, 0, 0, 0, 0, 0, 0])

    def test_state_holds_and_repeats_change_nothing(self):
        self.send(1, 0, True)
        self.send(15, 23, True)
        self.assertEqual(self.amounts(), [1] * 7)

    def test_long_silent_room_has_no_data(self):
        self.send(1, 0, 1)
        nights = self.trend(now=datetime(2026, 12, 5, 12, tzinfo=UTC))
        # Known until 1 December 00:00: the night of 30 November still has two hours of it
        self.assertEqual([p["amount"] for p in nights["points"]], [1, 1, 1, None, None, None, None])
        self.assertIsNone(nights["current"]["amount"])

    def test_unfinished_night_is_left_out(self):
        for hour, expected in ((5, date(2026, 11, 18)), (6, date(2026, 11, 19)), (23, date(2026, 11, 19))):
            with self.subTest(hour):
                self.assertEqual(get_last_night(datetime(2026, 11, 20, hour, tzinfo=UTC), UTC), expected)

    def test_current_state(self):
        self.send(19, 20, 1)
        self.send(20, 9, 0)
        result = self.trend()
        self.assertEqual(result["current"], {"percent": 0.0, "amount": 0, "total": 1, "no_data": 0})
        self.assertEqual(result["points"][-1]["amount"], 1)

    def test_percent_ignores_rooms_without_data(self):
        _, second = self.add_room("9002", type=self.type)
        self.add_room("9003", type=self.type)
        self.send(19, 20, 1)
        self.send(19, 20, 0, second)

        expected = {"percent": 50.0, "amount": 1, "total": 3, "no_data": 1}
        result = self.trend()
        self.assertEqual(result["points"][-1], {"date": date(2026, 11, 19), **expected})
        self.assertEqual(result["current"], expected)

    def test_any_device_makes_the_room_occupied(self):
        second = self.add_device(self.room, "occupancy-second")
        self.send(19, 20, 1)
        self.send(19, 21, 0, second)
        result = self.trend()
        self.assertEqual((result["points"][-1]["amount"], result["current"]["amount"]), (1, 1))

    def test_breakdown_by_room_type(self):
        _, untyped = self.add_room("9002")
        _, suite = self.add_room("9003", type=RoomType.objects.create(title="Apartment", tenant_id=TENANT))
        self.send(19, 20, 1)
        self.send(19, 20, 0, suite)
        self.send(19, 20, 1, untyped)

        result = self.trend()

        self.assertEqual(
            [(t["title"], t["points"][-1]["amount"], t["current"]["amount"]) for t in result["room_types"]],
            [("Apartment", 0, 0), ("Deluxe", 1, 1), (None, 1, 1)],
        )
        self.assertEqual(result["points"][-1]["amount"], 2)

    def test_filters(self):
        other, _ = self.add_room("9002")
        self.add_room("9003", tenant=OTHER_TENANT)

        def total(**params):
            return self.trend(**params)["points"][-1]["total"]

        self.assertEqual(total(), 2)
        self.assertEqual(total(room_types=[self.type.id]), 1)
        self.assertEqual(total(rooms=[other.id]), 1)
        self.assertEqual(total(excluded_rooms=[other.id, self.room.id]), 0)

    def test_nights_follow_the_time_zone(self):
        # 22:00-00:00 in Tashkent, evening in UTC
        self.send(14, 12, 0)
        self.send(18, 17, 1)
        self.send(18, 19, 0)
        self.assertEqual(self.amounts()[-2:], [0, 0])
        self.assertEqual(self.amounts(tz=ZoneInfo("Asia/Tashkent"))[-2:], [1, 0])

    def test_dates(self):
        self.send(2, 12, 1)
        self.send(4, 12, 0)
        result = self.trend(date_from=date(2026, 11, 1), date_to=date(2026, 11, 4))
        self.assertEqual([p["amount"] for p in result["points"]], [None, 1, 1, 0])
        clamped = self.trend(date_from=date(2026, 11, 18), date_to=date(2026, 12, 1))
        self.assertEqual(clamped["date_to"], date(2026, 11, 19))

    def test_serialized(self):
        self.send(19, 20, 1)
        data = OccupancyTrendSerializer(self.trend()).data
        self.assertEqual(data["points"][-1]["date"], "2026-11-19")
        self.assertEqual(data["room_types"][0]["id"], str(self.type.id))

    def test_params(self):
        query = OccupancyTrendParams.to_query(None, TENANT)
        self.assertEqual((query.period, query.date_from, query.tz), ("14d", None, ZoneInfo("UTC")))

        last = get_last_night(timezone.now(), UTC)
        for params in (
            {"period": "1y"},
            {"timezone": "Mars/Olympus"},
            {"room_types": [str(self.type.id)], "rooms": [str(self.room.id)]},
            {"date_to": last.isoformat()},
            {"date_from": (last + timedelta(days=2)).isoformat()},
            {"date_from": last.isoformat(), "date_to": (last - timedelta(days=1)).isoformat()},
            {"date_from": (last - timedelta(days=90)).isoformat()},
        ):
            with self.subTest(params), self.assertRaises(ValidationError):
                OccupancyTrendParams.to_query(params, TENANT)
