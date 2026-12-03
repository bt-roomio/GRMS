import logging
from collections import defaultdict
from datetime import timedelta

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.utils import timezone

from core.utils.date import to_datetime, to_ms
from main.models import Device
from main.observables.device import device_changed_message
from shuttle.models import AttributeKv
from shuttle.services.attribute_kv import publish_updates_attribute_batch
from shuttle.utils.has_changed_and_update import (
    get_cached_attributes_batch,
    invalidate_attributes_cache,
    set_cached_attributes,
)

logger = logging.getLogger(__name__)


def is_activity_debounced(connected, active_attr, last_activity_attr, device_status, now) -> bool:
    """True when an "online" message changes nothing worth writing: the device is already online
    everywhere and its lastActivityTime was written within DEVICE_ACTIVITY_DEBOUNCE_SEC.

    The window is measured on lastActivityTime, not on ``active``: ``active`` only moves on an
    online/offline transition, so for a device that stays online its timestamp is hours old and
    a debounce keyed on it never fires.
    """
    return bool(
        connected
        and device_status
        and active_attr is not None
        and active_attr.bool_v
        and last_activity_attr is not None
        and last_activity_attr.last_update_ts
        and last_activity_attr.last_update_ts > now - timedelta(seconds=settings.DEVICE_ACTIVITY_DEBOUNCE_SEC)
    )


def _publish_status_batch(devices):
    """Publish room_status/device for a set of devices with a single sync<->async
    boundary crossing instead of async_to_sync per publish (~9.4 ms per call due to
    spinning up the event loop). room_status is collapsed per tenant: it is a single tenant
    group with an identical payload, so sending it once per device is pointless."""
    channel_layer = get_channel_layer()
    if not channel_layer:
        return

    sends: list[tuple[str, dict]] = []
    seen_tenants: set = set()
    for device in devices:
        tenant_id = str(device.tenant_id)
        if tenant_id not in seen_tenants:
            seen_tenants.add(tenant_id)
            sends.append(
                (f"room_status_{tenant_id}", {"type": "get_latest_activity", "update": {"tenant_id": tenant_id}})
            )
        sends.append(device_changed_message(device))

    if not sends:
        return

    async def _fanout():
        for group_name, payload in sends:
            await channel_layer.group_send(group_name, payload)

    async_to_sync(_fanout)()


def update_activity_devices_batch(device_ids: list, connected: bool = True):
    """
    Batch processing of device activity: handles the list of device_ids in one pass
    (set-based DB queries and a single WebSocket publish) instead of N sequential
    Redis/DB round-trips per device. Mirrors the structure of state_device_batch_async.py.
    """
    if not device_ids:
        return

    device_ids = list(dict.fromkeys(device_ids))
    now = timezone.now()
    ts_now = to_ms(now)  # lastActivityTime keeps a Unix-ms value

    attr_map_by_device: dict = {}
    from_cache_by_device: dict = {}
    cached_tenant_by_device: dict = {}
    cached_status_by_device: dict = {}
    ids_needing_db = []

    # Step 1: Redis cache, one MGET for the whole batch (as in state_device_batch_async)
    cached_by_device = get_cached_attributes_batch(
        [str(device_id) for device_id in device_ids], ["active", "lastActivityTime"], AttributeKv.SERVER_SCOPE
    )
    for device_id in device_ids:
        cached_attrs = cached_by_device.get(str(device_id))

        if cached_attrs:
            attr_map = {}

            if "active" in cached_attrs and "id" in cached_attrs["active"]:
                active_data = cached_attrs["active"]
                attr_map["active"] = AttributeKv(
                    id=active_data["id"],
                    entity_id=device_id,
                    attribute_key="active",
                    attribute_type=AttributeKv.SERVER_SCOPE,
                    bool_v=active_data["bool_v"],
                    last_update_ts=to_datetime(active_data["last_update_ts"]),
                )
                cached_tenant_by_device[device_id] = active_data["tenant_id"]
                cached_status_by_device[device_id] = active_data.get("status", False)

            if "lastActivityTime" in cached_attrs and "id" in cached_attrs["lastActivityTime"]:
                last_data = cached_attrs["lastActivityTime"]
                attr_map["lastActivityTime"] = AttributeKv(
                    id=last_data["id"],
                    entity_id=device_id,
                    attribute_key="lastActivityTime",
                    attribute_type=AttributeKv.SERVER_SCOPE,
                    long_v=last_data["long_v"],
                    last_update_ts=to_datetime(last_data["last_update_ts"]),
                )
                cached_tenant_by_device.setdefault(device_id, last_data["tenant_id"])

            if attr_map:
                attr_map_by_device[device_id] = attr_map
                from_cache_by_device[device_id] = True
            else:
                ids_needing_db.append(device_id)
                from_cache_by_device[device_id] = False
        else:
            ids_needing_db.append(device_id)
            from_cache_by_device[device_id] = False

    # Step 2: One SELECT for all devices with a cache miss
    if ids_needing_db:
        attrs = AttributeKv.objects.filter(
            entity_id__in=ids_needing_db,
            attribute_type=AttributeKv.SERVER_SCOPE,
            attribute_key__in=["active", "lastActivityTime"],
        ).order_by()
        by_device: dict = defaultdict(dict)
        for attr in attrs:
            by_device[str(attr.entity_id)][attr.attribute_key] = attr
        for device_id in ids_needing_db:
            attr_map_by_device[device_id] = by_device.get(str(device_id), {})

    # Step 2.5: One Device query (tenant_id, status) for devices without a cached tenant_id
    device_info_by_id: dict = {}
    ids_for_device_info = [d for d in device_ids if d not in cached_tenant_by_device]
    if ids_for_device_info:
        rows = Device.objects.filter(id__in=ids_for_device_info).values("id", "tenant_id", "status")
        device_info_by_id = {str(r["id"]): r for r in rows}

    # Step 3: Prepare bulk operations
    to_update = []
    to_create = []
    connect_ids = []
    disconnect_ids = []
    devices_to_invalidate_cache = set()
    device_needs_update_map: dict = {}
    skip_devices = set()
    devices_with_changes = set()  # devices that actually have to_update/to_create
    devices_with_creates = set()  # devices with bulk_create: their ids are client-side, don't cache

    for device_id in device_ids:
        from_cache = from_cache_by_device[device_id]
        attr_map = attr_map_by_device.get(device_id, {})
        active_attr = attr_map.get("active")
        last_activity_attr = attr_map.get("lastActivityTime")
        current_device_status = (
            cached_status_by_device.get(device_id)
            if from_cache
            else device_info_by_id.get(str(device_id), {}).get("status", False)
        )

        if is_activity_debounced(connected, active_attr, last_activity_attr, current_device_status, now):
            skip_devices.add(device_id)
            continue

        device_needs_update = False

        if active_attr:
            if active_attr.bool_v != connected:
                active_attr.bool_v = connected
                active_attr.last_update_ts = now
                active_attr.entity_type = "DEVICE"
                to_update.append(active_attr)
                devices_with_changes.add(device_id)

            if current_device_status != connected:
                device_needs_update = True
        else:
            to_create.append(
                AttributeKv(
                    entity_id=device_id,
                    attribute_key="active",
                    entity_type="DEVICE",
                    attribute_type=AttributeKv.SERVER_SCOPE,
                    bool_v=connected,
                    last_update_ts=now,
                )
            )
            devices_with_changes.add(device_id)
            devices_with_creates.add(device_id)

        if last_activity_attr:
            if last_activity_attr.long_v != ts_now:
                last_activity_attr.long_v = ts_now
                last_activity_attr.last_update_ts = now
                last_activity_attr.entity_type = "DEVICE"
                to_update.append(last_activity_attr)
                devices_with_changes.add(device_id)
        else:
            to_create.append(
                AttributeKv(
                    entity_id=device_id,
                    attribute_key="lastActivityTime",
                    entity_type="DEVICE",
                    attribute_type=AttributeKv.SERVER_SCOPE,
                    long_v=ts_now,
                    last_update_ts=now,
                )
            )
            devices_with_changes.add(device_id)
            devices_with_creates.add(device_id)

        if device_needs_update:
            (connect_ids if connected else disconnect_ids).append(device_id)
            devices_to_invalidate_cache.add(str(device_id))

        device_needs_update_map[device_id] = device_needs_update

    # Step 4: Bulk write to the DB
    if to_update:
        AttributeKv.objects.bulk_update(to_update, fields=["bool_v", "long_v", "last_update_ts", "entity_type"])

    if to_create:
        AttributeKv.objects.bulk_create(to_create, ignore_conflicts=True)
        for attr in to_create:
            attr_map_by_device.setdefault(attr.entity_id, {})[attr.attribute_key] = attr

    if connect_ids:
        Device.objects.filter(id__in=connect_ids).update(status=True)
    if disconnect_ids:
        Device.objects.filter(id__in=disconnect_ids).update(status=False)

    for device_id_str in devices_to_invalidate_cache:
        invalidate_attributes_cache(device_id_str, AttributeKv.SERVER_SCOPE)

    # Step 5: One WebSocket publish and cache update for the whole batch
    if to_update or to_create:
        updates_by_device: dict = defaultdict(list)

        for device_id in device_ids:
            if device_id in skip_devices:
                continue

            # Publish/cache only devices with actual changes (as in the original)
            if device_id not in devices_with_changes:
                continue

            attr_map = attr_map_by_device.get(device_id, {})
            if not attr_map:
                continue

            from_cache = from_cache_by_device[device_id]
            device_needs_update = device_needs_update_map.get(device_id, False)

            tenant_id = cached_tenant_by_device.get(device_id) or device_info_by_id.get(str(device_id), {}).get(
                "tenant_id"
            )
            db_status = device_info_by_id.get(str(device_id), {}).get("status", False)
            current_status = (
                connected
                if device_needs_update
                else (cached_status_by_device.get(device_id) if from_cache else db_status)
            )

            device_key = f"{device_id}_{tenant_id}"
            cache_data = {}

            for attr_key, attr in attr_map.items():
                updates_by_device[device_key].append(
                    {
                        "entity": str(device_id),
                        "key_name": attr_key,
                        "last_update_ts": now,
                        "scope": AttributeKv.SERVER_SCOPE,
                        "value": attr.bool_v if attr_key == "active" else attr.long_v,
                    }
                )

                cache_attr = {
                    "id": str(attr.id),
                    "entity_id": str(device_id),
                    "tenant_id": str(tenant_id),
                    "last_update_ts": attr.last_update_ts,
                }
                if attr_key == "active":
                    cache_attr["bool_v"] = attr.bool_v
                    cache_attr["status"] = current_status
                elif attr_key == "lastActivityTime":
                    cache_attr["long_v"] = attr.long_v

                cache_data[attr_key] = cache_attr

            # For devices with bulk_create(ignore_conflicts) the attribute id is generated client-side
            # and on a creation race may not match the row actually saved. Don't cache
            # such an id: the next call gets a cache miss and re-reads the real id from the DB.
            if cache_data and device_id not in devices_with_creates:
                set_cached_attributes(str(device_id), cache_data, AttributeKv.SERVER_SCOPE, ttl=5)

        if updates_by_device:
            publish_updates_attribute_batch(updates_by_device)

    # Step 6: Publish room_status/device for devices whose status changed
    ids_for_room_status = [d for d in device_ids if device_needs_update_map.get(d)]
    if ids_for_room_status:
        _publish_status_batch(Device.objects.filter(id__in=ids_for_room_status))

    logger.debug(
        "[update_activity_devices_batch] Processed %d device(s), %d updated, %d created, %d debounced",
        len(device_ids),
        len(to_update),
        len(to_create),
        len(skip_devices),
    )
