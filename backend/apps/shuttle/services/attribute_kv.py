from collections import defaultdict

from channels.layers import get_channel_layer

from core.utils.group_send import send_to_groups
from shuttle.utils.has_changed_and_update import has_changed_attrs


def changed_attribute_sends(updates_by_device: dict[str, list[dict]]) -> list[tuple[str, dict]]:
    """
    Keep only the attributes that changed and address them to the tenant groups.

    Both groups are per tenant, so a tenant gets one message with the changes of all its devices
    instead of one per device.
    updates_by_device: { device_id_tenant_id: [ {entity, key_name, last_update_ts, scope, value}, ... ] }
    """
    changed_by_tenant: dict[str, list[dict]] = defaultdict(list)
    for device_id_tenant_id, messages in updates_by_device.items():
        device_id, tenant_id = device_id_tenant_id.split("_")
        changed_by_tenant[tenant_id].extend(has_changed_attrs(device_id, messages))

    return [
        (f"{base}_{tenant_id}", {"type": "get_latest_activity", "updates": changed})
        for tenant_id, changed in changed_by_tenant.items()
        if changed
        for base in ("attribute_kv_updates", "emergency_status")
    ]


def publish_updates_attribute_batch(updates_by_device: dict[str, list[dict]]):
    """Broadcast changed attributes from sync code (Celery tasks, management commands)."""
    channel_layer = get_channel_layer()
    if not channel_layer:
        raise ValueError("No channel layer")

    send_to_groups(channel_layer, changed_attribute_sends(updates_by_device))
