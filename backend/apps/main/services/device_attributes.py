from collections.abc import Iterable
from uuid import UUID

from django.utils import timezone

from main.models import Tenant
from shuttle.models import AttributeKv

RESET_TEMPLATE_TAGS_AFTER_CHECKOUT = "reset_template_tags_after_checkout"


def reset_template_tags_after_checkout(tenant_id: UUID) -> bool:
    """The tenant's general settings switch; False when it was never set."""
    value = (
        Tenant.objects.filter(pk=tenant_id)
        .values_list(f"additional_info__general_settings__{RESET_TEMPLATE_TAGS_AFTER_CHECKOUT}", flat=True)
        .first()
    )
    return bool(value)


def init_device_server_attributes(device_ids: Iterable[UUID], tenant_id: UUID) -> None:
    """
    Write the SERVER_SCOPE attributes every new device starts with, copied from the tenant's
    general settings. Existing attributes are left alone.
    """
    device_ids = list(device_ids)
    if not device_ids:
        return
    value = reset_template_tags_after_checkout(tenant_id)
    ts = timezone.now()
    AttributeKv.objects.bulk_create(
        [
            AttributeKv(
                entity_type="DEVICE",
                entity_id=device_id,
                attribute_type=AttributeKv.SERVER_SCOPE,
                attribute_key=RESET_TEMPLATE_TAGS_AFTER_CHECKOUT,
                bool_v=value,
                last_update_ts=ts,
            )
            for device_id in device_ids
        ],
        ignore_conflicts=True,
    )
