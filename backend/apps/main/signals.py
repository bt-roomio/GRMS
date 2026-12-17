import logging
import time

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from core.rabbitmq.config import close_rabbitmq, connect_to_rabbitmq, send_to_rabbitmq
from core.utils.cache import invalidate_quick_cache
from core.utils.helpers import safely_remove
from main.models import Dashboard, Device, DeviceProfile, Guest, PublicSpace, Room, RoomType
from main.observables.device import publish_device
from main.observables.guest import publish_guest_changes
from main.observables.room_detail import publish_room_detail_changes
from main.observables.room_status import publish_room_status
from main.services.device_attributes import init_device_server_attributes
from main.utils.default_state import AttributeConfig, update_room_device_attributes
from shuttle.models import AttributeKv

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Device)
def device_post_save(instance: Device, created=False, raw=False, **kwargs):
    if created and not raw:
        init_device_server_attributes([instance.id], instance.tenant_id)
    publish_room_status(instance)
    publish_device(instance)
    invalidate_quick_cache("devices", instance.tenant_id)


@receiver(post_delete, sender=Device)
def device_post_delete(instance: Device, **kwargs):
    invalidate_quick_cache("devices", instance.tenant_id)


@receiver([post_save, post_delete], sender=DeviceProfile)
def device_profile_cache_invalidate(instance: DeviceProfile, **kwargs):
    invalidate_quick_cache("device_profiles", instance.tenant_id)


@receiver([post_save, post_delete], sender=Room)
def room_cache_invalidate(instance: Room, **kwargs):
    invalidate_quick_cache("rooms", instance.tenant_id)


@receiver([post_save, post_delete], sender=RoomType)
def room_type_cache_invalidate(instance: RoomType, **kwargs):
    invalidate_quick_cache("room_types", instance.tenant_id)


@receiver([post_save, post_delete], sender=Dashboard)
def dashboard_cache_invalidate(instance: Dashboard, **kwargs):
    invalidate_quick_cache("dashboards", instance.tenant_id)


@receiver([post_save, post_delete], sender=PublicSpace)
def public_space_cache_invalidate(instance: PublicSpace, **kwargs):
    invalidate_quick_cache("public_spaces", instance.tenant_id)


@receiver([post_save, post_delete], sender=Guest)
def guest_cache_invalidate(instance: Guest, **kwargs):
    invalidate_quick_cache("guests", instance.tenant_id)


@receiver(post_save, sender=AttributeKv)
def update_state_of_room_and_status_device(sender, instance, **kwargs):
    if instance.attribute_type == AttributeKv.CLIENT_SCOPE and instance.attribute_key == "scanned_devices":
        AttributeKv.objects.update_or_create(
            attribute_key=instance.attribute_key,
            attribute_type=AttributeKv.SHARED_SCOPE,
            entity_id=instance.entity_id,
            defaults={"json_v": instance.json_v, "entity_type": "DEVICE"},
        )


@receiver(post_save, sender=Guest)
def guest_update(instance: Guest, **kwargs):
    publish_guest_changes(instance)


@receiver(pre_save, sender=Room)
def remember_room_state(instance: Room, **kwargs) -> None:
    """Remember the persisted state so post_save can tell a real check-in/check-out transition from a re-save."""
    update_fields = kwargs.get("update_fields") or []
    if "state" in update_fields:
        persisted = Room.objects.filter(id=instance.id).values_list("state", flat=True).first()
        instance.__dict__["_state_before_save"] = persisted


@receiver(post_save, sender=Room)
def room(instance: Room, **kwargs) -> None:
    """
    Main signal handler - orchestrates room state updates after Room save.

    Performs three operations:
    1. Removes duplicate states from room
    2. Sends WebSocket notification to clients
    3. Updates physical devices via RabbitMQ (only if state field changed)

    Args:
        instance: Room instance that was saved
        **kwargs: Signal kwargs, including 'update_fields' if using update()
    """
    # 1. Remove duplicates
    _remove_duplicate_states(instance)

    make_stable_room_state(instance)

    # 2. Send WebSocket notification
    send_room_status_websocket(instance)

    # 3. Update devices via RabbitMQ (only on a real check-in/check-out transition).
    # Re-sending the check-in trigger to an occupied room resets the controller from "guest inside" back to
    # "checked in", so repeated PMS events and guest edits must not reach the devices.
    update_fields = kwargs.get("update_fields", []) or []
    old_state = instance.__dict__.pop("_state_before_save", None)
    after_check_out = instance.__dict__.pop("_after_check_out", False)
    if after_check_out and _became_free(old_state, instance.state):
        _schedule_template_reset(instance)
    if not (settings.TESTING or settings.DEBUG or "state" not in update_fields) and _check_in_changed(
        old_state, instance.state
    ):
        _update_room_devices_status(instance)

    publish_room_detail_changes(instance)


def _became_free(old_state: list | None, new_state: list) -> bool:
    """The room had a checked-in guest and has none left (others may still be in it after one checks out)."""
    return old_state is not None and Room.CheckedIn in old_state and Room.CheckedIn not in new_state


def _schedule_template_reset(room: Room) -> None:
    """Re-apply the room devices' last global settings template once the check-out is committed."""
    from main.tasks import reapply_templates_after_checkout_task

    room_id = str(room.id)
    transaction.on_commit(lambda: reapply_templates_after_checkout_task.delay(room_id))


def _check_in_changed(old_state: list | None, new_state: list) -> bool:
    if old_state is None:
        return True
    return (Room.CheckedIn in old_state) != (Room.CheckedIn in new_state)


def _remove_duplicate_states(room: Room) -> None:
    """
    Remove duplicate states from room state list.

    Updates the room in database with deduplicated state list.

    Args:
        room: Room instance to process
    """
    try:
        Room.objects.filter(id=room.id).update(state=list(set(room.state)))
    except Exception:
        logger.exception("✗ Failed to remove duplicate states for room %s", room.number)


def make_stable_room_state(room: Room) -> None:
    """
    Control room state based on is_active, is_reservation or no one guests.
    if any (is_active == true and is_reservation == false) then room is checked in

    Uses QuerySet.update() instead of save() to avoid triggering post_save signal recursion.
    """
    active_guests = room.guests.filter(is_active=True, is_reservation=False)

    old_state = list(room.state)
    new_state = list(room.state)

    if active_guests.exists():
        new_state = safely_remove(new_state, Room.Available)
        if Room.CheckedIn not in new_state:
            new_state.append(Room.CheckedIn)
    else:
        new_state = safely_remove(new_state, Room.CheckedIn)

    if not active_guests.exists() and Room.Available not in new_state:
        new_state.append(Room.Available)

    Room.objects.filter(id=room.id).update(state=new_state)
    room.state = new_state

    if old_state != new_state:
        logger.debug("Room %s state: %s → %s", room.number, old_state, new_state)


def send_room_status_websocket(room: Room) -> None:
    """
    Send room status update to WebSocket clients.

    Sends update to all clients subscribed to room_status_{tenant_id} channel.

    Args:
        room: Room instance to send update for
    """
    try:
        channel_layer = get_channel_layer()
        if channel_layer is None:
            logger.warning("Channel layer not configured, skipping WebSocket notification")
            return

        message = {
            "id": str(room.id),
            "room_num": room.number,
            "tenant": str(room.tenant),
        }
        async_to_sync(channel_layer.group_send)(
            f"room_status_{room.tenant_id}", {"type": "get_latest_activity", **message}
        )
        logger.debug("✓ Sent WebSocket notification for room %s", room.number)
    except Exception:
        logger.exception("✗ Failed to send WebSocket notification for room %s", room.number)


def _get_tenant_general_settings(room: Room) -> dict:
    if isinstance(room.tenant.additional_info, dict):
        return room.tenant.additional_info.get("general_settings", {})
    return {}


def _update_room_devices_status(room: Room) -> None:
    logger.info("✓ Updating room attributes for room %s", room.number)
    try:
        swap_flag = isinstance(room.additional_info, dict) and room.additional_info.get("swap_flag", "") or ""
        is_swap_flag = swap_flag.isdigit() and bool(int(swap_flag))

        g_settings = _get_tenant_general_settings(room)
        check_in_trigger_value = g_settings.get("check_in_trigger_value", 1)
        check_out_trigger_value = g_settings.get("check_out_trigger_value", 1)

        if Room.CheckedIn in room.state:
            attrs = [
                AttributeConfig("Room reservation status", AttributeKv.SHARED_SCOPE, 1),
                AttributeConfig("Check-in trigger", AttributeKv.CLIENT_SCOPE, check_in_trigger_value),
            ]
        elif Room.Available in room.state:
            attrs = [
                AttributeConfig("Room reservation status", AttributeKv.SHARED_SCOPE, 0),
                AttributeConfig("Check-out trigger", AttributeKv.CLIENT_SCOPE, check_out_trigger_value),
            ]
        else:
            return

        logger.info("✓ Changing attributes: %s", attrs)
        # Materialize first: the DB writes must happen even when nothing is sent (swap_flag)
        updates = list(update_room_device_attributes(room, attrs))
        if is_swap_flag or not updates:
            return

        channel = connect_to_rabbitmq()
        try:
            for attr_data, attr_type, device_id, device_name in updates:
                send_msg_status_room(channel, attr_type, attr_data, device_id, device_name)
        finally:
            close_rabbitmq(channel)
    except Exception:
        logger.exception("✗ Failed to update room devices for room %s", room.number)


def send_msg_status_room(channel, attr_type, attr, device_id, device_name):
    message = {
        "targetDeviceUUID": device_id,
        "topic": "v1/gateway/rpc",
        "data": {"device": device_name, "data": {"id": int(time.time()), "method": "setAttribute", "params": attr}},
    }
    if attr_type == AttributeKv.SHARED_SCOPE:
        message["topic"] = "v1/gateway/attributes"
        message["data"]["data"] = attr

    logger.info("✓ Sending RPC: %s", message)
    send_to_rabbitmq(channel, message, routing_key="fromGRMS")
