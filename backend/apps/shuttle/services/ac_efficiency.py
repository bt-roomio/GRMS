"""How well the air conditioners keep the temperature the guests ask for.

Telemetry is irregular (a row per change or per poll), so averages are weighted by time: a value
holds until the next one of the same tag. The unit of work is one UTC day of one tenant, reduced
to hourly sums per device and cached in Redis. Room filters, bucket widths and time zones are
applied to those sums afterwards, so changing them recomputes nothing.

Reading a cold month takes seconds, so :func:`iter_ac_efficiency` loads it in portions, the newest
days first, and yields the result after each of them.
"""

import asyncio
import datetime
import hashlib
import json
import logging
from array import array
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import caches
from django.db import connection
from django.db.models import Q
from django.utils import timezone
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import LockError, RedisError
from redis.lock import Lock

from main.models import Device, Guest
from shuttle.models import TsKvDictionary

logger = logging.getLogger(__name__)

HOUR = 3600
DAY = 24 * HOUR

PERIOD_DAY = "24h"
PERIOD_WEEK = "7d"
PERIOD_MONTH = "30d"
PERIODS = (PERIOD_DAY, PERIOD_WEEK, PERIOD_MONTH)

# A device that sent none of its tags for this long is offline: its last values are not reused.
MAX_SILENCE = DAY
# How far back to look for the value a tag had when the period began.
SEED_LOOKBACK = datetime.timedelta(days=30)
# Late telemetry may still arrive for a day that has just ended.
DAY_CLOSE_DELAY = HOUR
OPEN_DAY_CACHE_TTL = 60
# Days read between two partial results: each portion is a second or so of a large hotel's telemetry.
PORTION_DAYS = 3
# A lock is renewed while its portion is being computed; one of a crashed process frees itself after this.
LOCK_TIMEOUT = 30
LOCK_RENEW_INTERVAL = LOCK_TIMEOUT / 3
LOCK_POLL_INTERVAL = 0.2
# Portions computed at once by a process: the other WebSocket streams share its database threads.
MAX_PARALLEL_LOADS = 2

# Readings outside these ranges are sensor faults or uninitialized registers.
ROOM_TEMP_RANGE = (5, 50)
SETPOINT_RANGE = (10, 35)
OUTDOOR_TEMP_RANGE = (-60, 60)

CACHE_NAME = "default"
KEY_PREFIX = "ac_efficiency:v1"
CACHE_ERRORS = (ConnectionInterrupted, RedisError)

AC_ON, SETPOINT, ROOM_TEMP = range(3)
# Sums kept per hour: seconds, then room temp, setpoint and |room temp - setpoint| times seconds.
WIDTH = 4

Interval = tuple[float, float]
# {device id: WIDTH sums for each of the 24 hours}
DaySums = dict[str, array]


@dataclass(frozen=True)
class Tags:
    ac_on: str
    setpoint: str
    room_temp: str


@dataclass(frozen=True)
class AcEfficiencyQuery:
    """What the widget shows. No ``room_types``/``rooms``: every room."""

    tenant_id: UUID
    tags: Tags
    period: str = PERIOD_DAY
    room_types: Sequence[UUID] = ()
    rooms: Sequence[UUID] = ()
    excluded_rooms: Sequence[UUID] = ()
    only_checked_in: bool = True
    only_ac_on: bool = True
    outdoor_device_id: UUID | None = None
    outdoor_tag: str | None = None
    tz: datetime.tzinfo | None = None


@dataclass
class _DeviceState:
    values: list[float | None] = field(default_factory=lambda: [None, None, None])
    # The values are accounted for up to this moment.
    since: float = 0
    # The last message with any of the tags.
    last_ts: float = 0


def bucket_edges(period: str, now: datetime.datetime, tz: datetime.tzinfo) -> list[datetime.datetime]:
    """Starts of the chart buckets plus the end of the last one, which contains ``now``.

    24 buckets of an hour, 56 of three hours, or 30 local calendar days.
    """
    local = now.astimezone(tz)
    if period == PERIOD_MONTH:
        today = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
        # Wall-clock arithmetic: a day is 23 or 25 hours long when the clocks change.
        return [today + datetime.timedelta(days=days) for days in range(-29, 2)]
    hours, count = (3, 56) if period == PERIOD_WEEK else (1, 24)
    last = local.replace(hour=local.hour - local.hour % hours, minute=0, second=0, microsecond=0)
    last = last.astimezone(datetime.UTC)
    return [last + datetime.timedelta(hours=hours * step) for step in range(1 - count, 2)]


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Union of stays: guests sharing a room must not count its hours twice."""
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _in_range(value: float | None, limits: tuple[float, float]) -> bool:
    return value is not None and limits[0] <= value <= limits[1]


def _get_stays(tenant_id, start: float, end: float, now: float) -> dict[UUID, list[Interval]]:
    """Checked-in time per room. ``check_out`` is the planned one, so an active guest stays until now.

    Reservations cancelled by a PMS before ``Guest.status`` existed look like finished stays, but nobody
    was ever checked in or out: they have neither source. A guest who left without a ``check_out`` is skipped, their stay has no known end.
    """
    came = Q(check_in_source__isnull=False) | Q(check_out_source__isnull=False)
    guests = Guest.objects.filter(
        Q(is_active=True) | (came & Q(check_out__gt=_from_ts(start))),
        tenant_id=tenant_id,
        is_reservation=False,
        room__isnull=False,
        check_in__lt=_from_ts(end),
    ).values_list("room_id", "check_in", "check_out", "is_active")
    stays: dict[UUID, list[Interval]] = defaultdict(list)
    for room_id, check_in, check_out, is_active in guests:
        left = check_out.timestamp() if check_out else now
        if is_active:
            left = max(left, now)
        if left > check_in.timestamp():
            stays[room_id].append((check_in.timestamp(), left))
    return {room_id: merge_intervals(intervals) for room_id, intervals in stays.items()}


def _from_ts(ts: float) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(ts, datetime.UTC)


def _fetch_seed(device_ids: Sequence[str], key_ids: Sequence[int], start: float) -> list[tuple]:
    """The last value of every tag of every device before ``start``."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT d.id::text, k.id, EXTRACT(EPOCH FROM v.ts)::float8, v.value
            FROM unnest(%s::uuid[]) AS d(id)
            CROSS JOIN unnest(%s::int[]) AS k(id)
            CROSS JOIN LATERAL (
                SELECT ts, COALESCE(dbl_v, long_v, bool_v::int)::float8 AS value
                FROM shuttle_ts_kv
                WHERE entity_id = d.id AND key = k.id AND ts < %s AND ts >= %s
                ORDER BY ts DESC
                LIMIT 1
            ) v
            """,
            [list(device_ids), list(key_ids), _from_ts(start), _from_ts(start) - SEED_LOOKBACK],
        )
        return cursor.fetchall()


def _fetch_rows(device_ids: Sequence[str], key_ids: Sequence[int], start: float, end: float) -> list[tuple]:
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT entity_id::text, key, EXTRACT(EPOCH FROM ts)::float8,
                   COALESCE(dbl_v, long_v, bool_v::int)::float8
            FROM shuttle_ts_kv
            WHERE entity_id = ANY(%s::uuid[]) AND key = ANY(%s) AND ts >= %s AND ts < %s
            ORDER BY ts
            """,
            [list(device_ids), list(key_ids), _from_ts(start), _from_ts(end)],
        )
        return cursor.fetchall()


class _DayCalculator:
    """Walks consecutive UTC days, carrying the last known values of each device over midnight."""

    def __init__(self, query: AcEfficiencyQuery, now: float):
        self.only_checked_in = query.only_checked_in
        self.only_ac_on = query.only_ac_on
        self.now = now
        self.tenant_id = tenant_id = query.tenant_id
        tags = query.tags
        self.rooms = {
            str(device_id): room_id
            for device_id, room_id in Device.objects.filter(
                tenant_id=tenant_id, room__active=True, room__tenant_id=tenant_id
            ).values_list("id", "room_id")
        }
        names = {tags.ac_on: AC_ON, tags.setpoint: SETPOINT, tags.room_temp: ROOM_TEMP}
        self.slots = {
            key_id: names[key]
            for key_id, key in TsKvDictionary.objects.filter(key__in=names).values_list("key_id", "key")
        }

    def run(self, days: Sequence[int]) -> dict[int, DaySums]:
        """``days``: starts (Unix seconds) of adjacent UTC days, ascending."""
        # Without setpoint or room temperature there is nothing to compare.
        if not self.rooms or not {SETPOINT, ROOM_TEMP} <= set(self.slots.values()):
            return {day: {} for day in days}
        stays = _get_stays(self.tenant_id, days[0], days[-1] + DAY, self.now) if self.only_checked_in else {}
        device_ids, key_ids = list(self.rooms), list(self.slots)
        states: dict[str, _DeviceState] = defaultdict(_DeviceState)
        for device_id, key_id, ts, value in _fetch_seed(device_ids, key_ids, days[0]):
            state = states[device_id]
            state.values[self.slots[key_id]] = value
            state.last_ts = max(state.last_ts, ts)

        result = {}
        for day in days:
            sums: DaySums = {}
            end = min(day + DAY, self.now)
            for state in states.values():
                state.since = day
            for device_id, key_id, ts, value in _fetch_rows(device_ids, key_ids, day, end):
                state = states[device_id]
                slot = self.slots[key_id]
                # Most rows repeat the previous value (polling) and only prove the device is alive.
                if state.values[slot] != value or ts - state.last_ts > MAX_SILENCE:
                    self._add(sums, day, device_id, state, ts, stays)
                    state.values[slot] = value
                    state.since = ts
                state.last_ts = ts
            for device_id, state in states.items():
                self._add(sums, day, device_id, state, end, stays)
            result[day] = sums
        return result

    def _add(self, sums: DaySums, day: int, device_id: str, state: _DeviceState, until: float, stays) -> None:
        start, end = state.since, min(until, state.last_ts + MAX_SILENCE)
        if end <= start:
            return
        ac_on, setpoint, room_temp = state.values
        if not _in_range(setpoint, SETPOINT_RANGE) or not _in_range(room_temp, ROOM_TEMP_RANGE):
            return
        if self.only_ac_on and ac_on != 1:
            return
        assert setpoint is not None and room_temp is not None
        spans = [(start, end)]
        if self.only_checked_in:
            room_stays = stays.get(self.rooms[device_id], ())
            spans = [(max(start, a), min(end, b)) for a, b in room_stays if a < end and b > start]
        for a, b in spans:
            while a < b:
                hour = int((a - day) // HOUR)
                stop = min(b, day + (hour + 1) * HOUR)
                seconds = stop - a
                hours = sums.get(device_id)
                if hours is None:
                    hours = sums[device_id] = array("d", bytes(8 * WIDTH * 24))
                offset = hour * WIDTH
                hours[offset] += seconds
                hours[offset + 1] += room_temp * seconds
                hours[offset + 2] += setpoint * seconds
                hours[offset + 3] += abs(room_temp - setpoint) * seconds
                a = stop


def _day_cache_key(query: AcEfficiencyQuery, day: int) -> str:
    tags = query.tags
    fingerprint = json.dumps([tags.ac_on, tags.setpoint, tags.room_temp, query.only_checked_in, query.only_ac_on])
    digest = hashlib.sha1(fingerprint.encode(), usedforsecurity=False).hexdigest()
    return f"{KEY_PREFIX}:{query.tenant_id}:{digest}:{day}"


def _day_cache_ttl(day: int, now: float) -> int:
    ttl = settings.AC_EFFICIENCY_CACHE_TTL
    if day + DAY + DAY_CLOSE_DELAY > now:
        return min(ttl, OPEN_DAY_CACHE_TTL)
    # Spread over [ttl, 2 * ttl): days computed together must not all expire together,
    # a cold month takes seconds to read.
    return ttl + ttl * (day // DAY % 30) // 30


def _adjacent_runs(days: Iterable[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    for day in days:
        if runs and day - runs[-1][-1] == DAY:
            runs[-1].append(day)
        else:
            runs.append([day])
    return runs


async def _read_cached_days(query: AcEfficiencyQuery, days: Iterable[int]) -> dict[int, DaySums]:
    if settings.AC_EFFICIENCY_CACHE_TTL <= 0:
        return {}
    keys = {day: _day_cache_key(query, day) for day in days}
    try:
        cached = await caches[CACHE_NAME].aget_many(keys.values())
    except CACHE_ERRORS as exc:
        logger.warning("ac_efficiency cache read failed: %s", exc)
        return {}
    return {day: _unpack(cached[key]) for day, key in keys.items() if key in cached}


def _compute_days(query: AcEfficiencyQuery, days: Sequence[int], now: float) -> dict[int, DaySums]:
    calculator = _DayCalculator(query, now)
    result: dict[int, DaySums] = {}
    for run in _adjacent_runs(days):
        result.update(calculator.run(run))
    if settings.AC_EFFICIENCY_CACHE_TTL > 0:
        try:
            for day, sums in result.items():
                caches[CACHE_NAME].set(_day_cache_key(query, day), _pack(sums), _day_cache_ttl(day, now))
        except CACHE_ERRORS as exc:
            logger.warning("ac_efficiency cache write failed: %s", exc)
    return result


class _Loads:
    """Portions being computed in one event loop."""

    def __init__(self):
        self.tasks: dict[tuple, asyncio.Task[dict[int, DaySums]]] = {}
        self.slots = asyncio.Semaphore(MAX_PARALLEL_LOADS)


_loads: WeakKeyDictionary[asyncio.AbstractEventLoop, _Loads] = WeakKeyDictionary()


async def _load_portion(query: AcEfficiencyQuery, days: Sequence[int], now: float) -> dict[int, DaySums]:
    """Compute the days, or join whoever is already computing them.

    The work belongs to a task of its own, not to the subscriber: a query cannot be stopped halfway,
    so when the subscriber leaves, the portion is finished and cached for the next one.
    """
    loads = _loads.setdefault(asyncio.get_running_loop(), _Loads())
    key = (_day_cache_key(query, days[-1]), *days)
    task = loads.tasks.get(key)
    if task is None:
        task = loads.tasks[key] = asyncio.create_task(_run_load(loads, query, days, now))
        task.add_done_callback(lambda _: loads.tasks.pop(key, None))
    return await asyncio.shield(task)


async def _run_load(loads: _Loads, query: AcEfficiencyQuery, days: Sequence[int], now: float) -> dict[int, DaySums]:
    if settings.AC_EFFICIENCY_CACHE_TTL <= 0:
        async with loads.slots:
            return await sync_to_async(_compute_days)(query, days, now)

    lock = None
    try:
        lock = caches[CACHE_NAME].lock(
            f"{_day_cache_key(query, days[-1])}:lock", timeout=LOCK_TIMEOUT, thread_local=False
        )
        # Ends at the latest when the lock of a crashed process expires.
        while not await asyncio.to_thread(lock.acquire, blocking=False):
            await asyncio.sleep(LOCK_POLL_INTERVAL)
            cached = await _read_cached_days(query, days)
            if len(cached) == len(days):
                return cached
    except CACHE_ERRORS as exc:
        logger.warning("ac_efficiency cache lock failed: %s", exc)
        lock = None

    renewal = asyncio.create_task(_renew_lock(lock)) if lock else None
    try:
        async with loads.slots:
            # Another process may have finished between our first read and the lock.
            result = await _read_cached_days(query, days)
            missing = [day for day in days if day not in result]
            if missing:
                result.update(await sync_to_async(_compute_days)(query, missing, now))
        return result
    finally:
        if lock and renewal:
            renewal.cancel()
            try:
                await asyncio.to_thread(lock.release)
            except CACHE_ERRORS as exc:
                logger.warning("ac_efficiency cache unlock failed: %s", exc)


async def _renew_lock(lock: Lock) -> None:
    while True:
        await asyncio.sleep(LOCK_RENEW_INTERVAL)
        try:
            await asyncio.to_thread(lock.extend, LOCK_TIMEOUT, replace_ttl=True)
        except LockError:
            logger.warning("ac_efficiency cache lock was lost")
            return
        except CACHE_ERRORS as exc:
            logger.warning("ac_efficiency cache lock renewal failed: %s", exc)


def _newest_portion(missing: Sequence[int]) -> list[int]:
    return _adjacent_runs(missing)[-1][-PORTION_DAYS:]


def _pack(sums: DaySums) -> dict[str, bytes]:
    # Single precision (7 digits) halves the entry and is far more than the sensors give.
    return {device_id: array("f", hours).tobytes() for device_id, hours in sums.items()}


def _unpack(packed: dict[str, bytes]) -> DaySums:
    return {device_id: array("f", hours) for device_id, hours in packed.items()}


def get_outdoor_sums(device_id, tag: str, edges: Sequence[float], now: float) -> list[list[float]]:
    """``[seconds, temperature * seconds]`` per bucket for the outdoor sensor."""
    sums = [[0.0, 0.0] for _ in edges[1:]]
    key_id = TsKvDictionary.objects.filter(key=tag).values_list("key_id", flat=True).first()
    if key_id is None:
        return sums
    end = min(edges[-1], now)
    rows = _fetch_seed([str(device_id)], [key_id], edges[0]) + _fetch_rows([str(device_id)], [key_id], edges[0], end)
    bucket = 0
    for index, (_, _, ts, value) in enumerate(rows):
        until = rows[index + 1][2] if index + 1 < len(rows) else end
        start, until = max(ts, edges[0]), min(until, ts + MAX_SILENCE)
        if not _in_range(value, OUTDOOR_TEMP_RANGE):
            continue
        while start < until:
            while edges[bucket + 1] <= start:
                bucket += 1
            stop = min(until, edges[bucket + 1])
            sums[bucket][0] += stop - start
            sums[bucket][1] += value * (stop - start)
            start = stop
    return sums


def _averages(totals: Sequence[float], rooms: int, outdoor: Sequence[float] | None) -> dict[str, Any]:
    seconds = totals[0]
    room_temp, setpoint, deviation = (round(total / seconds, 2) if seconds else None for total in totals[1:])
    return {
        "room_temp": room_temp,
        "setpoint": setpoint,
        "deviation": deviation,
        "outdoor_temp": round(outdoor[1] / outdoor[0], 2) if outdoor and outdoor[0] else None,
        "rooms": rooms,
        "hours": round(seconds / HOUR, 2),
    }


class _Window:
    """Everything one result needs besides the telemetry sums of the rooms."""

    def __init__(self, query: AcEfficiencyQuery, now: datetime.datetime):
        self.query = query
        self.now = now
        self.now_ts = now.timestamp()
        self.edges = bucket_edges(query.period, now, query.tz or ZoneInfo(settings.TIME_ZONE))
        self.edges_ts = [edge.timestamp() for edge in self.edges]
        self.days = list(range(int(self.edges_ts[0] // DAY) * DAY, int(self.now_ts) + 1, DAY))
        self.device_rooms: dict[str, UUID] = {}
        self.outdoor: list[list[float]] | None = None

    def load(self) -> None:
        query = self.query
        devices = Device.objects.filter(tenant_id=query.tenant_id, room__active=True, room__tenant_id=query.tenant_id)
        if query.room_types:
            devices = devices.filter(room__type_id__in=query.room_types)
        if query.rooms:
            devices = devices.filter(room_id__in=query.rooms)
        if query.excluded_rooms:
            devices = devices.exclude(room_id__in=query.excluded_rooms)
        self.device_rooms = {str(device_id): room_id for device_id, room_id in devices.values_list("id", "room_id")}
        if query.outdoor_device_id and query.outdoor_tag:
            self.outdoor = get_outdoor_sums(query.outdoor_device_id, query.outdoor_tag, self.edges_ts, self.now_ts)

    def result(self, day_sums: dict[int, DaySums]) -> dict[str, Any]:
        """Averages of the buckets whose days are all loaded; the others are left out."""
        count = len(self.edges) - 1
        totals = [[0.0] * WIDTH for _ in range(count)]
        rooms: list[set[UUID]] = [set() for _ in range(count)]
        loaded = [True] * count
        bucket = 0
        for day in self.days:
            sums = [
                (self.device_rooms[device_id], hours)
                for device_id, hours in day_sums.get(day, {}).items()
                if device_id in self.device_rooms
            ]
            for hour in range(24):
                start = day + hour * HOUR
                if start < self.edges_ts[0]:
                    continue
                if start > self.now_ts:
                    break
                while self.edges_ts[bucket + 1] <= start:
                    bucket += 1
                if day not in day_sums:
                    loaded[bucket] = False
                    continue
                offset = hour * WIDTH
                for room_id, hours in sums:
                    if hours[offset]:
                        rooms[bucket].add(room_id)
                        for index in range(WIDTH):
                            totals[bucket][index] += hours[offset + index]

        ready = [index for index in range(count) if loaded[index]]
        outdoor = self.outdoor
        return {
            "period": self.query.period,
            "start": self.edges[0],
            "end": self.now,
            "loading": len(ready) < count,
            "progress": round(100 * sum(day in day_sums for day in self.days) / len(self.days)),
            "summary": _averages(
                [sum(totals[index][column] for index in ready) for column in range(WIDTH)],
                len(set().union(*(rooms[index] for index in ready))),
                [sum(outdoor[index][column] for index in ready) for column in range(2)] if outdoor else None,
            ),
            "points": [
                {
                    "ts": self.edges[index],
                    **_averages(totals[index], len(rooms[index]), outdoor[index] if outdoor else None),
                }
                for index in ready
            ],
        }


async def iter_ac_efficiency(
    query: AcEfficiencyQuery, now: datetime.datetime | None = None
) -> AsyncIterator[dict[str, Any]]:
    """The result over the days already cached, then again after every loaded portion.

    The last one is complete (``loading`` is false).
    """
    window = _Window(query, now or timezone.now())
    await sync_to_async(window.load)()
    if not window.device_rooms:
        yield window.result({day: {} for day in window.days})
        return
    day_sums = await _read_cached_days(query, window.days)
    yield await sync_to_async(window.result)(day_sums)
    while missing := [day for day in window.days if day not in day_sums]:
        day_sums.update(await _load_portion(query, _newest_portion(missing), window.now_ts))
        yield await sync_to_async(window.result)(day_sums)
