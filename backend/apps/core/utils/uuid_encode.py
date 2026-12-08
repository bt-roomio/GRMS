import json
from datetime import date, datetime
from uuid import UUID


class UUIDEncoder(json.JSONEncoder):
    """UUIDs as hex, dates and datetimes as ISO 8601."""

    def default(self, o):
        if isinstance(o, UUID):
            return o.hex
        if isinstance(o, (datetime, date)):
            return o.isoformat()
        return super().default(o)


def json_default(o):
    """``default=`` for ``json.dumps``: dates as ISO 8601, anything else (UUID, Decimal, ...) as ``str``."""
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    return str(o)
