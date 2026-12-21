import logging
import re
from collections.abc import Callable
from typing import Any, ClassVar

from django.conf import settings

from alarms.channels.base import DeliveryError, QuotaExceeded
from alarms.constants import SEVERITY_RANK
from alarms.notifications.message import alarm_lines, tenant_title, timezone_offset
from alarms.whatsapp import quota
from alarms.whatsapp.client import WhatsAppClient
from alarms.whatsapp.exceptions import WhatsAppAPIError, WhatsAppSenderRejected, WhatsAppUnavailable

logger = logging.getLogger(__name__)

# Meta refuses template parameters with newlines, tabs or more than four
# consecutive spaces, and the whole body is capped at 1024 characters.
WHITESPACE = re.compile(r"\s+")
MAX_PARAM_LENGTH = 200
EMPTY_PARAM = "—"


class WhatsAppChannel:
    """
    One approved template per message, one message per recipient — the Cloud
    API has no broadcast. The template is a summary rather than the full list
    Telegram and email get, because a parameter cannot span lines::

        {{1}}: alarm update.
        New: {{2}}. Cleared: {{3}}.
        Top: {{4}}
        See the roomio panel for details.

    Sender: roomio's own WhatsApp Business number for every hotel
    (``WA_PHONE_NUMBER_ID``, ``WA_ACCESS_TOKEN``), so the template
    (``WA_ALARM_TEMPLATE``, ``WA_TEMPLATE_LANGUAGE``) is approved once, in
    roomio's account. A hotel only lists its recipients. Meta bills roomio,
    so every hotel has a daily message budget (``alarms.whatsapp.quota``);
    past it, alarms are marked as skipped instead of sent.

    Each number is its own target with its own ``AlarmNotification`` rows
    (``whatsapp:<number>``): a timeout retries that number alone, and a number
    added later catches up on the active alarms.
    """

    name: ClassVar[str] = "whatsapp"
    defaults: ClassVar[dict[str, Any]] = {"enabled": False, "recipients": [], "last_error": None}

    def __init__(self, client_factory: Callable[[], WhatsAppClient] = WhatsAppClient):
        self.client_factory = client_factory

    def is_configured(self, config: dict) -> bool:
        return bool(config.get("enabled") and config.get("recipients"))

    def targets(self, config: dict) -> list[tuple[str, dict]]:
        # One target per number: each message is a separate paid call, so a
        # number that failed is retried alone. "whatsapp:" + 15 digits fits
        # AlarmNotification.channel.
        return [(f"{self.name}:{phone}", {**config, "recipients": [phone]}) for phone in config["recipients"]]

    def send(self, tenant, config: dict, raised: list, cleared: list) -> None:
        """
        Sends to every number in ``config["recipients"]`` and stops at the
        first failure. The dispatcher passes one number at a time (see
        ``targets``), so a failure never hides who already got the message.

        Raises ``ChannelNotConfigured`` (no sender on this installation, or
        Meta refused it) for the dispatcher to skip WhatsApp for every hotel
        this tick, and ``QuotaExceeded`` once the hotel's budget is spent.
        """
        params = build_params(tenant, raised, cleared)

        with self.client_factory() as client:
            for phone in config["recipients"]:
                if not quota.take(tenant):
                    raise QuotaExceeded(f"Daily WhatsApp limit of {quota.daily_limit(tenant)} messages reached")
                try:
                    client.send_template(phone, settings.WA_ALARM_TEMPLATE, settings.WA_TEMPLATE_LANGUAGE, params)
                except (WhatsAppAPIError, WhatsAppUnavailable) as exc:
                    quota.release(tenant)
                    raise DeliveryError(f"{phone}: {exc.description}", permanent=exc.is_permanent) from exc
                except WhatsAppSenderRejected as exc:
                    quota.release(tenant)
                    # roomio's token or template: nothing a hotel can fix.
                    logger.error("WhatsApp sender rejected: %s", exc)
                    raise


def build_params(tenant, raised: list, cleared: list) -> list[str]:
    return [
        clean(tenant_title(tenant)),
        str(len(raised)),
        str(len(cleared)),
        clean(headline(tenant, raised, cleared)),
    ]


def headline(tenant, raised: list, cleared: list) -> str:
    """The most severe new alarm, or the first cleared one when nothing is new."""
    is_raised = bool(raised)
    if raised:
        alarm = min(raised, key=lambda a: (SEVERITY_RANK.get(a.severity, len(SEVERITY_RANK)), a.start_ts))
    elif cleared:
        alarm = cleared[0]
    else:
        return EMPTY_PARAM

    line = alarm_lines([alarm], timezone_offset(tenant), raised=is_raised)[0]
    where = f" · {line.room}" if line.room else ""
    icon = line.icon if is_raised else "✅"
    return f"{icon} {line.time}{where} — {line.text}"


def clean(text: str) -> str:
    """Meta rejects the whole message over one bad parameter, empty ones included."""
    text = WHITESPACE.sub(" ", text).strip()
    if len(text) > MAX_PARAM_LENGTH:
        text = text[: MAX_PARAM_LENGTH - 1] + "…"
    return text or EMPTY_PARAM
