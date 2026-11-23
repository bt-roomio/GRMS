from datetime import datetime

from core.utils.date import to_datetime


def parse_peer_time(value) -> datetime | None:
    """A NetBird timestamp (RFC 3339, naive taken as UTC) as an aware datetime; ``None`` if unparseable."""
    try:
        return to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
