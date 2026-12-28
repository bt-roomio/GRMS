"""History of the connectivity attributes: every change of ``active`` and ``gatewayActive``
(SERVER_SCOPE in AttributeKv) is also written to ``shuttle_ts_kv`` under the same key."""

from collections.abc import Iterable
from datetime import datetime

from django.db import transaction

from main.models import Device
from shuttle.models import AttributeKv, TsKv, TsKvDictionary
from shuttle.services.ts_kv_history_cache import mark_devices_updated

STATE_HISTORY_KEYS = frozenset({"active", "gatewayActive"})


def existing_device_ids(device_ids: Iterable) -> set[str]:
    return {str(pk) for pk in Device.objects.filter(id__in=set(device_ids)).values_list("id", flat=True)}


def record_state_history(attributes: Iterable[AttributeKv], ts: datetime) -> None:
    """
    Append a history row per given attribute; other keys and scopes are ignored.

    The writers of these attributes bypass ``post_save`` (bulk operations), so each of them
    calls this with the attributes it has just created or changed. Bulk writers do it in the
    transaction of the change itself: once the change is committed the value no longer
    differs, and a retry would have nothing to record.
    """
    changed = [
        attr
        for attr in attributes
        if attr.attribute_key in STATE_HISTORY_KEYS
        and attr.attribute_type == AttributeKv.SERVER_SCOPE
        and attr.bool_v is not None
    ]
    if not changed:
        return

    # A device deleted while its attributes are still cached would fail the whole insert on
    # the foreign key: ignore_conflicts does not cover it.
    known_ids = existing_device_ids(attr.entity_id for attr in changed)
    changed = [attr for attr in changed if str(attr.entity_id) in known_ids]
    if not changed:
        return

    key_ids = {
        key: TsKvDictionary.objects.get_or_create(key=key)[0].key_id for key in {attr.attribute_key for attr in changed}
    }
    TsKv.objects.bulk_create(
        [
            TsKv(entity_id=attr.entity_id, key_id=key_ids[attr.attribute_key], ts=ts, bool_v=attr.bool_v)
            for attr in changed
        ],
        batch_size=1000,
        ignore_conflicts=True,
    )
    transaction.on_commit(lambda: mark_devices_updated(known_ids))


def save_activity_attributes(to_update: list[AttributeKv], to_create: list[AttributeKv], ts: datetime) -> None:
    """Write ``active``/``lastActivityTime`` changes and their history, all or nothing."""
    if not to_update and not to_create:
        return

    with transaction.atomic():
        if to_update:
            AttributeKv.objects.bulk_update(to_update, fields=["bool_v", "long_v", "last_update_ts", "entity_type"])
        if to_create:
            # One deleted device must not roll back the changes of the whole batch.
            known_ids = existing_device_ids(attr.entity_id for attr in to_create)
            to_create = [attr for attr in to_create if str(attr.entity_id) in known_ids]
            AttributeKv.objects.bulk_create(to_create, ignore_conflicts=True)
        record_state_history([*to_update, *to_create], ts)
