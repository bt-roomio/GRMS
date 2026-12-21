"""
Daily per-tenant limit on WhatsApp messages from roomio's number.

Every message is a paid call billed to roomio, so each hotel gets a budget of
messages per day of its own time zone: ``Tenant.whatsapp_daily_limit``, or
``WA_DAILY_LIMIT`` when unset. The counter lives in Redis, like the
dispatcher's per-minute rate limiter; it is a cost guard, not an accounting
record, so a Redis outage lets messages through rather than silencing alarms.
"""

import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import caches
from django.utils import timezone

from alarms.notifications.message import timezone_offset

logger = logging.getLogger(__name__)

# The key outlives its day by one so a late tick still finds it.
COUNTER_TTL_SEC = 2 * 24 * 3600


def daily_limit(tenant) -> int:
    limit = tenant.whatsapp_daily_limit
    return settings.WA_DAILY_LIMIT if limit is None else limit


def counter_key(tenant, now: datetime | None = None) -> str:
    day = ((now or timezone.now()) + timedelta(hours=timezone_offset(tenant))).date()
    return f"alarms:wa-quota:{tenant.id}:{day.isoformat()}"


def sent_today(tenant, now: datetime | None = None) -> int:
    try:
        return int(caches["default"].get(counter_key(tenant, now)) or 0)
    except Exception:
        logger.warning("WhatsApp quota counter unavailable for tenant %s", tenant.id, exc_info=True)
        return 0


def take(tenant, now: datetime | None = None) -> bool:
    """Counts one message, or returns False when the tenant has none left today."""
    limit = daily_limit(tenant)
    if limit <= 0:
        return False

    cache = caches["default"]
    key = counter_key(tenant, now)
    try:
        cache.add(key, 0, timeout=COUNTER_TTL_SEC)
        if cache.incr(key) <= limit:
            return True
        # Over by one: give it back so the counter shows what really went out.
        cache.decr(key)
        return False
    except Exception:
        logger.warning("WhatsApp quota counter unavailable for tenant %s", tenant.id, exc_info=True)
        return True


def release(tenant, now: datetime | None = None) -> None:
    """Gives back a message that did not go out."""
    try:
        caches["default"].decr(counter_key(tenant, now))
    except Exception:
        logger.warning("WhatsApp quota counter unavailable for tenant %s", tenant.id, exc_info=True)
