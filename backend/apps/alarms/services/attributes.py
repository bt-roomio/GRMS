"""
Server-scope attribute helpers.

The per-device notification toggle is a server attribute rather than a column,
which is the ThingsBoard way: the rule reads it as an ordinary condition filter
and no schema changes are needed to add the next toggle.
"""

from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from alarms.constants import ATTR_GATEWAY_ACTIVE
from main.models import Device
from shuttle.models import AttributeKv
from shuttle.services.state_history import record_state_history

ENTITY_TYPE = "DEVICE"

COLUMN_FOR_TYPE = {
    bool: "bool_v",
    int: "long_v",
    float: "dbl_v",
    str: "str_v",
}


def value_column(value: Any) -> str:
    # bool before int: bool is a subclass of int and would land in long_v.
    return COLUMN_FOR_TYPE.get(type(value), "json_v")


def set_server_attribute(device_id, key: str, value: Any) -> AttributeKv:
    column = value_column(value)
    attribute, _ = AttributeKv.objects.update_or_create(
        entity_type=ENTITY_TYPE,
        attribute_type=AttributeKv.SERVER_SCOPE,
        entity_id=device_id,
        attribute_key=key,
        defaults={column: value, "last_update_ts": timezone.now()},
    )
    return attribute


def set_gateway_active(device_ids, value: bool) -> int:
    """
    Mirror a gateway's state onto the devices behind it.

    This is the whole gateway-cascade answer. The watchdog already silences a
    dead gateway's devices, and without this flag every rule on them would
    raise one alarm per device — hundreds for a single physical incident. The
    evaluator reads it for every device (``DataSnapshot.behind_dead_gateway``)
    and suppresses all create rules while it is false, so tenants need not
    repeat the guard in each rule.

    ``device_ids`` is an iterable of ids or a single-column queryset; a
    queryset stays a subquery, so only the ids that change travel through Python.
    """
    if not isinstance(device_ids, QuerySet):
        device_ids = list(device_ids)
        if not device_ids:
            return 0

    now = timezone.now()
    scope = {
        "entity_id__in": device_ids,
        "attribute_type": AttributeKv.SERVER_SCOPE,
        "attribute_key": ATTR_GATEWAY_ACTIVE,
    }

    known = AttributeKv.objects.filter(**scope).values("entity_id")
    missing_ids = Device.objects.filter(id__in=device_ids).exclude(id__in=known).values_list("id", flat=True)
    missing = [
        AttributeKv(
            entity_type=ENTITY_TYPE,
            attribute_type=AttributeKv.SERVER_SCOPE,
            entity_id=device_id,
            attribute_key=ATTR_GATEWAY_ACTIVE,
            bool_v=value,
            last_update_ts=now,
        )
        for device_id in missing_ids
    ]

    # Overlapping watchdog runs must not both report the same change: the second one waits on
    # the row locks and then no longer matches the rows the first one has changed.
    with transaction.atomic():
        created = []
        if missing:
            AttributeKv.objects.bulk_create(missing, ignore_conflicts=True)
            # Ids are generated here, so only the rows that were really inserted are found.
            created = list(AttributeKv.objects.filter(id__in=[attribute.id for attribute in missing]))

        # Only rows that actually differ, so a steady installation writes nothing.
        stale = list(
            AttributeKv.objects.select_for_update()
            .filter(**scope)
            .filter(Q(bool_v=not value) | Q(bool_v__isnull=True))
            .order_by("id")
        )
        if stale:
            AttributeKv.objects.filter(id__in=[attribute.id for attribute in stale]).update(
                bool_v=value, last_update_ts=now
            )
            for attribute in stale:
                attribute.bool_v = value

        changed = created + stale
        record_state_history(changed, now)
    return len(changed)


def get_server_attribute(device_id, key: str, default: Any = None) -> Any:
    attribute = AttributeKv.objects.filter(
        entity_id=device_id,
        attribute_type=AttributeKv.SERVER_SCOPE,
        attribute_key=key,
    ).first()
    if attribute is None:
        return default
    value = attribute.get_value
    return default if value is None else value
