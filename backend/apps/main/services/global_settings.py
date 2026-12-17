import logging
from collections import defaultdict
from datetime import datetime
from uuid import UUID

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.rabbitmq.config import close_rabbitmq, connect_to_rabbitmq, send_to_rabbitmq
from main.models import Device, GlobalSettingsTemplate
from main.services.device_attributes import RESET_TEMPLATE_TAGS_AFTER_CHECKOUT, reset_template_tags_after_checkout
from shuttle.models import AttributeKv, Relation
from shuttle.utils.attributes_message import build_attributes_message
from shuttle.utils.find_compatible_field import find_compatible_field

logger = logging.getLogger(__name__)

TEMPLATE_ID_KEY = "template_id"
VALUE_FIELDS = ("bool_v", "str_v", "long_v", "dbl_v", "json_v")


def apply_template(template: GlobalSettingsTemplate, room_ids: list[UUID]) -> list[UUID]:
    """
    Apply a global settings template to the active devices of the given rooms:
    ``config`` goes to SHARED_SCOPE, the template id to SERVER_SCOPE, ``used`` is incremented
    when at least one device received the template.

    Attributes are written with one bulk upsert per call; the websocket publish and the
    RabbitMQ push of the shared attributes run in Celery once the transaction commits.
    """
    devices = list(Device.objects.filter(room_id__in=room_ids, is_active=True).values_list("id", "tenant_id"))
    return _write_template(template, devices, count_usage=True)


def reapply_templates_after_checkout(room_id: UUID) -> list[UUID]:
    """
    After a check-out, re-apply to the room's devices the template they were last given
    (SERVER_SCOPE ``template_id``) with its current config, undoing what the guest changed.

    Only devices whose own ``reset_template_tags_after_checkout`` attribute is true, or whose
    tenant has the general setting on, are reset. Devices without a template, or whose template
    was deleted, are skipped. ``used`` is not incremented: it counts manual applications.
    """
    devices = dict(Device.objects.filter(room_id=room_id, is_active=True).values_list("id", "tenant_id"))
    if not devices:
        return []

    server_attrs: dict[UUID, dict] = {}
    for attr in AttributeKv.objects.filter(
        entity_id__in=devices,
        attribute_type=AttributeKv.SERVER_SCOPE,
        attribute_key__in=(TEMPLATE_ID_KEY, RESET_TEMPLATE_TAGS_AFTER_CHECKOUT),
    ):
        server_attrs.setdefault(attr.entity_id, {})[attr.attribute_key] = attr.get_value

    tenant_switch = {tenant_id: reset_template_tags_after_checkout(tenant_id) for tenant_id in set(devices.values())}
    by_template: dict[str, list[tuple[UUID, UUID]]] = defaultdict(list)
    for device_id, tenant_id in devices.items():
        attrs = server_attrs.get(device_id, {})
        template_id = attrs.get(TEMPLATE_ID_KEY)
        if template_id and (tenant_switch[tenant_id] or attrs.get(RESET_TEMPLATE_TAGS_AFTER_CHECKOUT) is True):
            by_template[str(template_id)].append((device_id, tenant_id))
    if not by_template:
        return []

    templates = {
        str(template.id): template
        for template in GlobalSettingsTemplate.objects.filter(
            id__in=_valid_uuids(by_template), tenant_id__in=set(devices.values())
        )
    }
    reset: list[UUID] = []
    for template_id, template_devices in by_template.items():
        template = templates.get(template_id)
        if template is None:
            logger.warning("Room %s: template %s no longer exists, devices not reset", room_id, template_id)
            continue
        # A template belongs to one tenant; never push it to another tenant's device.
        own = [(device_id, tenant_id) for device_id, tenant_id in template_devices if tenant_id == template.tenant_id]
        reset.extend(_write_template(template, own, count_usage=False))
    logger.info("Room %s: template re-applied to %d devices after check-out", room_id, len(reset))
    return reset


def _valid_uuids(values) -> list[UUID]:
    result = []
    for value in values:
        try:
            result.append(UUID(value))
        except ValueError:
            logger.warning("Ignoring malformed template_id %r", value)
    return result


def _write_template(
    template: GlobalSettingsTemplate, devices: list[tuple[UUID, UUID]], *, count_usage: bool
) -> list[UUID]:
    """
    Write the template to the devices (``config`` to SHARED_SCOPE, its id to SERVER_SCOPE) with one bulk
    upsert; the websocket publish and the RabbitMQ push run in Celery once the transaction commits.
    """
    from main.tasks import push_shared_attributes_task
    from shuttle.tasks import publish_updates_attribute_batch_task

    device_ids = [device_id for device_id, _ in devices]
    shared_fields = find_compatible_field(template.config or {})
    scoped_fields = [
        (AttributeKv.SHARED_SCOPE, shared_fields),
        (AttributeKv.SERVER_SCOPE, find_compatible_field({TEMPLATE_ID_KEY: str(template.id)})),
    ]
    shared = {key: value for key, (_, value) in shared_fields.items()}
    ts = timezone.now()

    objects, updates_by_device = [], {}
    for device_id, tenant_id in devices:
        updates = updates_by_device[f"{device_id}_{tenant_id}"] = []
        for scope, fields in scoped_fields:
            for key, (field, value) in fields.items():
                objects.append(_attribute(device_id, scope, key, field, value, ts))
                updates.append(
                    {"entity": str(device_id), "key_name": key, "last_update_ts": ts, "scope": scope, "value": value}
                )

    # Same lock order as the mq-async upserts to avoid deadlocks with them.
    objects.sort(key=lambda attr: (attr.entity_type, attr.attribute_type, str(attr.entity_id), attr.attribute_key))

    if not objects:
        return device_ids

    with transaction.atomic():
        AttributeKv.objects.bulk_create(
            objects,
            update_conflicts=True,
            update_fields=[*VALUE_FIELDS, "last_update_ts"],
            unique_fields=["entity_type", "attribute_type", "entity_id", "attribute_key"],
        )
        if count_usage:
            GlobalSettingsTemplate.objects.filter(pk=template.pk).update(used=F("used") + 1)

        transaction.on_commit(lambda: publish_updates_attribute_batch_task.delay(updates_by_device))
        if shared:
            ids = [str(device_id) for device_id in device_ids]
            transaction.on_commit(lambda: push_shared_attributes_task.delay(ids, shared))

    return device_ids


def _attribute(device_id: UUID, scope: str, key: str, field: str, value, ts: datetime) -> AttributeKv:
    values = dict.fromkeys(VALUE_FIELDS) | {field: value}
    return AttributeKv(
        entity_id=device_id,
        entity_type="DEVICE",
        attribute_type=scope,
        attribute_key=key,
        last_update_ts=ts,
        **values,
    )


def push_shared_attributes(device_ids: list[str], attributes: dict) -> None:
    """Push the attributes to every device over a single RabbitMQ connection."""
    devices = Device.objects.filter(id__in=device_ids).only("id", "name", "additional_info")
    gateways: dict = {}
    relations = (
        Relation.objects.filter(to_id_id__in=device_ids, from_id__additional_info__gateway=True)
        .order_by("created_at")
        .values_list("to_id_id", "from_id_id")
    )
    for to_id, from_id in relations:
        gateways.setdefault(to_id, from_id)

    pushed = 0
    channel = connect_to_rabbitmq()
    try:
        for device in devices:
            is_gateway = bool(device.additional_info and device.additional_info.get("gateway"))
            if not is_gateway and device.id not in gateways:
                logger.warning("Device %s has no parent gateway, shared attributes not pushed", device.id)
                continue
            send_to_rabbitmq(channel, build_attributes_message(device, gateways.get(device.id), attributes))
            pushed += 1
    finally:
        close_rabbitmq(channel)
    logger.info("Global settings template attributes pushed to %d of %d devices", pushed, len(device_ids))
