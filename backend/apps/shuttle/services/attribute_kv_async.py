"""Async versions of the publish functions for use in an async context (mq_async.py)"""

import asyncio

from channels.layers import get_channel_layer

from shuttle.services.attribute_kv import changed_attribute_sends


async def publish_updates_attribute_batch_async(updates_by_device: dict[str, list[dict]]):
    """Async version of publish_updates_attribute_batch for use in an async context."""
    channel_layer = get_channel_layer()
    if not channel_layer:
        raise ValueError("No channel layer")

    sends = changed_attribute_sends(updates_by_device)
    if sends:
        await asyncio.gather(*[channel_layer.group_send(group, payload) for group, payload in sends])
