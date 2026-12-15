from django.db import transaction

from access_manager.models import Card, GuestCard, NeedSyncDevice, StaffCard
from access_manager.utilits.need_sync import need_sync
from main.models import Guest


def activate_guest_card(cards, device, guest, is_pwd=False, user=None, source=None):
    """`user` and `source` (Guest.SOURCE) are recorded on the guest cards this creates."""
    error_cards = []
    for card_number in cards:
        try:
            card, created = Card.objects.get_or_create(
                number=card_number,
                tenant_id=guest.tenant_id,
                defaults={"is_active": True, "is_pwd": is_pwd},
            )
            if not created and not card.is_active:
                card.is_active = True
                card.save(update_fields=["is_active"])

            if not _assign_guest_card(card, guest, user, source):
                continue
            NeedSyncDevice.objects.filter(card=card, device=device).update(need_sync=False)
        except Exception as e:
            need_sync(cards, device, 1, user=user, reason=f"Card activation failed: {e}", source=source)
            error_cards.append({"card_number": card_number, "error": str(e)})
    message = "Some cards are not activated."
    return {
        "success": error_cards == [],
        "error_cards": error_cards,
        "message": message if error_cards else "Successfully activated guest card.",
    }


def activate_staff_card(cards, staff, device):
    for card_number in cards:
        card, created = Card.objects.get_or_create(
            number=card_number, tenant_id=staff.tenant_id, defaults={"is_active": True}
        )
        if not created and not card.is_active:
            card.is_active = True
            card.save(update_fields=["is_active"])

        if StaffCard.objects.filter(staff=staff, card=card, is_active=True).exists():
            continue

        StaffCard.objects.create(staff=staff, card=card, is_active=True)
        NeedSyncDevice.objects.filter(card=card, device=device).update(need_sync=False)

    return {
        "success": True,
        "device": device.name,
        "message": "Successfully activated staff card.",
    }


def _assign_guest_card(card, guest, user, source) -> bool:
    """Give `card` to `guest`; False when they already hold it.

    The database keeps a card unique per guest only: sharing it is allowed between the stays of one
    multi-room reservation and nobody else, which is checked here. The card row is locked so that two
    activations running at once (parallel RPC tasks, two encoders) cannot both pass the check.
    """
    with transaction.atomic():
        Card.objects.select_for_update().filter(pk=card.pk).first()
        if GuestCard.objects.filter(guest=guest, card=card, is_active=True).exists():
            return False
        foreign_holder = (
            GuestCard.objects.filter(card=card, is_active=True)
            .exclude(guest=guest)
            .exclude(guest__in=Guest.objects.reservation_siblings(guest))
            .exists()
        )
        if foreign_holder:
            raise ValueError(f"Card {card.number} is already assigned to another guest")
        GuestCard.objects.create(
            guest=guest,
            card=card,
            is_active=True,
            created_by_id=user,
            updated_by_id=user,
            updated_source=source,
        )
    return True
