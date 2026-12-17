import logging
import subprocess
from datetime import time as time_cls
from datetime import timedelta
from uuid import UUID

from celery import shared_task
from django.db.models import Count, Q
from django.utils import timezone
from pika.exceptions import AMQPError

from access_manager.utilits.dispatch_card_rpc import dispatch_card_rpc
from core.utils.cloudflare import CloudflareUnavailable
from core.utils.helpers import safely_remove
from main.models import Guest, Room
from main.services.nodered import deprovision_nodered, provision_nodered
from main.utils.access_context import get_guest_access_context

logger = logging.getLogger(__name__)

# How long after its check-out time a guest with auto_check_out is checked out.
AUTO_CHECK_OUT_DELAY = timedelta(hours=6)


@shared_task(name="main.tasks.auto_check_out")
def auto_check_out():
    logger.info("Auto check out task run.")
    six_hours_ago = timezone.now() - AUTO_CHECK_OUT_DELAY
    guests = Guest.objects.filter(is_active=True, auto_check_out=True, check_out__lte=six_hours_ago)
    guests_room_ids = set(guests.values_list("room_id", flat=True))

    access_context = get_guest_access_context(guests)  # ty: ignore
    cards = access_context.get("cards")
    if access_context.get("cards"):
        for device in access_context.get("devices"):  # ty: ignore
            _ = dispatch_card_rpc(str(device.id), cards, 0, source=Guest.SOURCE.AUTO)

    guests.update(is_active=False, check_out_source=Guest.SOURCE.AUTO, check_out_by=None)

    rooms_with_active_guest_counts = Room.objects.annotate(
        active_guest_count=Count(
            "guests",
            filter=Q(guests__is_active=True, guests__auto_check_out=True, guests__check_out__lte=six_hours_ago),
        )
    ).filter(Q(active_guest_count__gt=0) | Q(id__in=guests_room_ids))

    for room in rooms_with_active_guest_counts:
        room.state = safely_remove(room.state, Room.CheckedIn)
        room.state.append(Room.Available)
        room.save_after_check_out()

    logger.info("auto checkout task successfully finish.")


def _block_time_reached(g_settings, now_epoch):
    block_time = time_cls.fromisoformat(str(g_settings.get("guest_auto_block_time") or "12:00:00"))
    block_seconds = block_time.hour * 3600 + block_time.minute * 60 + block_time.second
    offset_hours = g_settings.get("timezone") or 0
    now_seconds = (now_epoch + offset_hours * 3600) % 86400
    return now_seconds >= block_seconds


@shared_task
def auto_block():
    logger.info("Auto block task run.")
    now = timezone.now()
    now_epoch = int(now.timestamp())
    candidates = Guest.objects.filter(
        tenant__additional_info__general_settings__guest_auto_block=True,
        is_active=True,
        check_out__lte=now,
        auto_check_out=False,
    ).select_related("tenant")

    guest_ids = [
        guest.id
        for guest in candidates
        if _block_time_reached((guest.tenant.additional_info or {}).get("general_settings", {}), now_epoch)
    ]

    logger.info("Auto block: %d guests to block", len(guest_ids))
    guests = Guest.objects.filter(id__in=guest_ids)
    access_context = get_guest_access_context(guests)  # ty: ignore
    guest_cards = access_context.get("guest_cards")
    cards = access_context.get("cards")
    if access_context.get("cards"):
        guest_cards.update(is_blocked=True)  # ty: ignore
        for device in access_context.get("devices"):  # ty: ignore
            _ = dispatch_card_rpc(str(device.id), cards, 0, source=Guest.SOURCE.AUTO)

    logger.info("auto block task successfully finish.")


# Retried only on failures that can pass by themselves; a failed provisioning is
# visible in tenant.additional_info["nodered"] and re-run with `provision_nodered`.
# The time limits leave room for `up -d` pulling the image.
@shared_task(
    name="main.tasks.provision_nodered_task",
    autoretry_for=(CloudflareUnavailable, subprocess.TimeoutExpired),
    retry_backoff=30,
    max_retries=3,
    soft_time_limit=600,
    time_limit=660,
)
def provision_nodered_task(tenant_id):
    provision_nodered(tenant_id)


@shared_task(
    name="main.tasks.deprovision_nodered_task",
    autoretry_for=(CloudflareUnavailable, subprocess.TimeoutExpired),
    retry_backoff=30,
    max_retries=3,
    soft_time_limit=600,
    time_limit=660,
)
def deprovision_nodered_task(slug, dns_record_id=None):
    deprovision_nodered(slug, dns_record_id)


@shared_task(
    name="main.tasks.push_shared_attributes_task",
    autoretry_for=(AMQPError,),
    retry_kwargs={"max_retries": 3, "countdown": 30},
    ignore_result=True,
)
def push_shared_attributes_task(device_ids: list[str], attributes: dict):
    """Fire-and-forget push of shared attributes (e.g. an applied global settings template) to devices."""
    from main.services.global_settings import push_shared_attributes

    push_shared_attributes(device_ids, attributes)


@shared_task(name="main.tasks.reapply_templates_after_checkout_task", ignore_result=True)
def reapply_templates_after_checkout_task(room_id: str):
    """Re-apply the last global settings template to a room's devices after a check-out."""
    from main.services.global_settings import reapply_templates_after_checkout

    reapply_templates_after_checkout(UUID(room_id))
