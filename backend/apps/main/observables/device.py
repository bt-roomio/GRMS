import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from main.models import Device

logger = logging.getLogger(__name__)


def device_changed_message(instance: Device) -> tuple[str, dict]:
    """Group name and payload notifying subscribers that a device changed.

    Consumers only use it as a signal to re-query their lists, so the payload carries just the id:
    serializing the device here would cost DB queries per save for data nobody reads.
    """
    return (
        f"device_{instance.tenant_id}",
        {"type": "device_latest_activity", "update": {"id": str(instance.id)}},
    )


def publish_device(instance: Device):
    channel_layer = get_channel_layer()

    if not channel_layer:
        return

    async_to_sync(channel_layer.group_send)(*device_changed_message(instance))
    logger.debug("Published device changes %s", instance.name)


async def publish_device_async(instance: Device):
    """Async version of publish_device for use in an async context."""
    channel_layer = get_channel_layer()

    if not channel_layer:
        return

    await channel_layer.group_send(*device_changed_message(instance))
    logger.debug("Published device changes %s", instance.name)
