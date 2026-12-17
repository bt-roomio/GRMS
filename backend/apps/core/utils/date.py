import time
from calendar import monthrange
from datetime import date, datetime
from datetime import timezone as tz

from django.utils import timezone

months = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}


def month_first_last_days(day=timezone.now()):
    _, last_day = monthrange(day.year, day.month)
    return date(day.year, day.month, 1), date(day.year, day.month, last_day)


def add_months(source_date, extra):
    """
    Source: https://stackoverflow.com/a/4131114/5407526
    """
    month = source_date.month - 1 + extra
    year = source_date.year + month // 12
    month = month % 12 + 1
    day = min(source_date.day, monthrange(year, month)[1])
    return date(year, month, day)


def get_weekday(date):
    return f"{date.weekday() + 1}_{date.strftime('%A').lower()}"


def datetime_unix(date_time: datetime):
    """
    Convert a datetime object to a Unix timestamp (seconds since epoch).
    """
    return time.mktime(date_time.timetuple())


def datetime_to_unix(date_time):
    """
    Convert a datetime object or ISO format string to a Unix timestamp (seconds since epoch).

    Args:
        date_time (datetime or str): A datetime object (can be timezone-aware or naive)
                                     or an ISO format datetime string.

    Returns:
        int: Unix timestamp in seconds.
    """
    # If input is a string, parse it first
    if isinstance(date_time, str):
        date_time = datetime.fromisoformat(date_time.replace("Z", "+00:00"))

    # Handle datetime objects
    if isinstance(date_time, datetime):
        if date_time.tzinfo is None:
            # If naive datetime, assume UTC
            date_time = date_time.replace(tzinfo=tz.utc)

        return int(date_time.timestamp())

    raise ValueError(f"Input must be a datetime object or ISO format string, got {type(date_time)}")


def unix_to_datetime(timestamp):
    """
    Convert a Unix timestamp (seconds or milliseconds) to a timezone-aware datetime object in UTC.

    Args:
        timestamp (int, float, or str): Unix timestamp in seconds (10-digit) or milliseconds (13-digit).
    Returns:
        datetime: Timezone-aware datetime in UTC.
    """
    ts = float(timestamp)

    if ts > 1e10:
        ts /= 1000.0

    return datetime.fromtimestamp(ts, tz=tz.utc)


def to_datetime(value) -> datetime | None:
    """A timezone-aware datetime from a datetime, an ISO 8601 string or a Unix timestamp (s or ms)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if timezone.is_aware(value) else timezone.make_aware(value, tz.utc)
    if isinstance(value, str) and not value.lstrip("-").replace(".", "", 1).isdigit():
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed, tz.utc)
    return unix_to_datetime(value)


def to_ms(value) -> int | None:
    """Unix milliseconds of a datetime (or anything :func:`to_datetime` takes)."""
    dt = to_datetime(value)
    return None if dt is None else int(dt.timestamp() * 1000)


def to_date(value) -> date | None:
    """A date from a date, an ISO 8601 string or a Unix timestamp (s or ms); ``None`` for empty values."""
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) == 10 and value[4] == "-":
        return date.fromisoformat(value)
    dt = to_datetime(value)
    return None if dt is None else dt.date()
