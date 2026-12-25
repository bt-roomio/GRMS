"""Share of rooms people slept in, per night, by the "Occupancy State" tag.

A controller derives the tag from a presence sensor and the door contact: 1 while somebody is inside.
Guests go out and staff come in during the day, so a day is described by its night: the room is occupied
if somebody was inside for at least ``MIN_OCCUPIED``. The tag is sent irregularly and holds in between.
"""

import datetime
import hashlib
import logging
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import caches
from django.db import connection
from django.utils import timezone
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import RedisError

from main.models import Device, Room
from shuttle.constants import Occupancy_State
from shuttle.models import TsKvDictionary, TsKvLatest

logger = logging.getLogger(__name__)

PERIOD_DAYS = {"7d": 7, "14d": 14, "30d": 30}
DEFAULT_PERIOD = "14d"
MAX_DAYS = 90
# The night of a date starts that evening and ends the next morning, local time.
NIGHT_START = datetime.time(22)
NIGHT_END = datetime.time(6)
MIN_OCCUPIED = datetime.timedelta(hours=1)
# A room silent for longer has no known state. Healthy devices may repeat the tag only once in several days.
MAX_SILENCE = datetime.timedelta(days=30)

CACHE_NAME = "default"
KEY_PREFIX = "occupancy_trend:v1"
# Shorter than the refresh interval of the stream, so that every refresh brings new data.
CACHE_TTL = 50
CACHE_ERRORS = (ConnectionInterrupted, RedisError)

# One value per night of the period; None: not known
States = list[bool | None]


@dataclass(frozen=True)
class OccupancyTrendQuery:
    """What the widget shows. ``date_from`` overrides ``period``. No ``room_types``/``rooms``: every room."""

    tenant_id: UUID
    period: str = DEFAULT_PERIOD
    date_from: datetime.date | None = None
    date_to: datetime.date | None = None
    room_types: Sequence[UUID] = ()
    rooms: Sequence[UUID] = ()
    excluded_rooms: Sequence[UUID] = ()
    tz: ZoneInfo | None = None


def get_occupancy_trend(query: OccupancyTrendQuery) -> dict[str, Any]:
    """The result shared by everyone who has the same widget open."""
    digest = hashlib.sha1(repr(query).encode(), usedforsecurity=False).hexdigest()
    key = f"{KEY_PREFIX}:{digest}"
    try:
        cached = caches[CACHE_NAME].get(key)
    except CACHE_ERRORS as exc:
        logger.warning("occupancy_trend cache read failed: %s", exc)
        cached = None
    if cached is not None:
        return cached
    result = compute_occupancy_trend(query)
    try:
        caches[CACHE_NAME].set(key, result, CACHE_TTL)
    except CACHE_ERRORS as exc:
        logger.warning("occupancy_trend cache write failed: %s", exc)
    return result


def compute_occupancy_trend(query: OccupancyTrendQuery, now: datetime.datetime | None = None) -> dict[str, Any]:
    now = now or timezone.now()
    tz = query.tz or ZoneInfo(settings.TIME_ZONE)
    days = _get_days(query, get_last_night(now, tz))

    rooms = Room.objects.filter(tenant_id=query.tenant_id, active=True)
    if query.room_types:
        rooms = rooms.filter(type_id__in=query.room_types)
    if query.rooms:
        rooms = rooms.filter(id__in=query.rooms)
    if query.excluded_rooms:
        rooms = rooms.exclude(id__in=query.excluded_rooms)
    room_types = {
        room_id: (type_id, title) for room_id, type_id, title in rooms.values_list("id", "type", "type__title")
    }

    devices = {
        str(device_id): room_id
        for device_id, room_id in Device.objects.filter(tenant_id=query.tenant_id, room__in=room_types).values_list(
            "id", "room_id"
        )
    }
    nights = _get_room_nights(room_types, devices, days, tz)
    current = _get_current_states(room_types, devices, now)
    by_type: dict[tuple[UUID | None, str | None], list[UUID]] = defaultdict(list)
    for room_id, room_type in room_types.items():
        by_type[room_type].append(room_id)

    def summarize(room_ids: Iterable[UUID]) -> dict[str, Any]:
        room_ids = list(room_ids)
        return {
            "current": _count([current[room_id] for room_id in room_ids]),
            "points": [
                {"date": day, **_count([nights[room_id][index] for room_id in room_ids])}
                for index, day in enumerate(days)
            ],
        }

    return {
        "date_from": days[0],
        "date_to": days[-1],
        **summarize(room_types),
        "room_types": [
            {"id": type_id, "title": title, **summarize(room_ids)}
            # Rooms without a type come last
            for (type_id, title), room_ids in sorted(by_type.items(), key=lambda item: (item[0][1] is None, item[0][1]))
        ],
    }


def get_last_night(now: datetime.datetime, tz: datetime.tzinfo) -> datetime.date:
    """The date of the last night that is over."""
    local = now.astimezone(tz)
    return local.date() - datetime.timedelta(days=1 if local.time() >= NIGHT_END else 2)


def _get_days(query: OccupancyTrendQuery, last_night: datetime.date) -> list[datetime.date]:
    if query.date_from:
        first, last = query.date_from, min(query.date_to or last_night, last_night)
    else:
        first, last = last_night - datetime.timedelta(days=PERIOD_DAYS[query.period] - 1), last_night
    return [first + datetime.timedelta(days=offset) for offset in range((last - first).days + 1)]


def _get_room_nights(
    room_ids: Iterable[UUID], devices: dict[str, UUID], days: Sequence[datetime.date], tz: ZoneInfo
) -> dict[UUID, States]:
    """A room with several devices sending the tag is occupied if any of them says so."""
    result: dict[UUID, States] = {room_id: [None] * len(days) for room_id in room_ids}
    key_id = TsKvDictionary.objects.filter(key=Occupancy_State).values_list("key_id", flat=True).first()
    if not devices or key_id is None:
        return result

    nights = [
        (
            datetime.datetime.combine(day, NIGHT_START, tz).timestamp(),
            datetime.datetime.combine(day + datetime.timedelta(days=1), NIGHT_END, tz).timestamp(),
        )
        for day in days
    ]
    rows = _fetch_rows(list(devices), key_id, nights[0][0] - MAX_SILENCE.total_seconds(), nights[-1][1])
    for device_id, device_rows in groupby(rows, key=itemgetter(0)):
        states = result[devices[device_id]]
        for index, seconds in _occupied_seconds([(ts, value) for _, ts, value in device_rows], nights).items():
            states[index] = bool(states[index]) or seconds >= MIN_OCCUPIED.total_seconds()
    return result


def _occupied_seconds(values: Sequence[tuple[float, float]], nights: Sequence[tuple[float, float]]) -> dict[int, float]:
    """Seconds with the tag at 1 in each night the state of the device is known for."""
    result: dict[int, float] = {}
    first = 0
    for position, (ts, value) in enumerate(values):
        until = min(
            values[position + 1][0] if position + 1 < len(values) else nights[-1][1],
            ts + MAX_SILENCE.total_seconds(),
        )
        while first < len(nights) and nights[first][1] <= ts:
            first += 1
        index = first
        while index < len(nights) and nights[index][0] < until:
            start, end = nights[index]
            seconds = min(until, end) - max(ts, start) if value == 1 else 0
            result[index] = result.get(index, 0) + seconds
            index += 1
    return result


def _fetch_rows(device_ids: list[str], key_id: int, start: float, end: float) -> list[tuple[str, float, float]]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT entity_id::text, EXTRACT(EPOCH FROM ts)::float8, value
            FROM (
                SELECT entity_id, ts, COALESCE(dbl_v, long_v, bool_v::int)::float8 AS value
                FROM shuttle_ts_kv
                WHERE entity_id = ANY(%s::uuid[]) AND key = %s
                  AND ts >= to_timestamp(%s) AND ts < to_timestamp(%s)
            ) t
            WHERE value IS NOT NULL
            ORDER BY entity_id, ts
            """,
            [device_ids, key_id, start, end],
        )
        return cursor.fetchall()


def _get_current_states(
    room_ids: Iterable[UUID], devices: dict[str, UUID], now: datetime.datetime
) -> dict[UUID, bool | None]:
    result: dict[UUID, bool | None] = dict.fromkeys(room_ids)
    latest = TsKvLatest.objects.filter(
        entity_id__in=list(devices), key__key=Occupancy_State, ts__gte=now - MAX_SILENCE
    ).values_list("entity_id", "dbl_v", "long_v", "bool_v")
    for device_id, *values in latest:
        value = next((value for value in values if value is not None), None)
        if value is not None:
            room_id = devices[str(device_id)]
            result[room_id] = bool(result[room_id]) or value == 1
    return result


def _count(states: Sequence[bool | None]) -> dict[str, Any]:
    amount, no_data = states.count(True), states.count(None)
    known = len(states) - no_data
    return {
        "percent": round(100 * amount / known, 1) if known else None,
        "amount": amount if known else None,
        "total": len(states),
        "no_data": no_data,
    }
