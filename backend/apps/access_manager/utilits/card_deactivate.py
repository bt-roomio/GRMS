from django.db.models import Q

from access_manager.models import CardDeviceSlot, GuestCard, NeedSyncDevice, StaffCard


def deactivate_guest_card(cards, device, sync, user=None, source=None, guest=None):
    """`guest`, when the request was made for one, picks their row: a card shared by the stays of a
    multi-room reservation has a row per stay, possibly more than one behind the same device."""
    error_cards = []
    for card in cards:
        try:
            rows = GuestCard.objects.filter(
                Q(guest__room__door_lock_device=device) | Q(guest__room=device.room), card__number=card, is_active=True
            )
            instance = (rows.filter(guest=guest) if guest else rows).first()
            if instance:
                instance.is_active = False
                instance.is_blocked = False
                instance.updated_by_id = user
                instance.updated_source = source
                instance.save(update_fields=["is_active", "is_blocked", "updated_at", "updated_by", "updated_source"])
            CardDeviceSlot.objects.filter(card_number=card, device=device).delete()
            NeedSyncDevice.objects.filter(card__number=card, device=device).update(need_sync=False)
        except Exception:
            not sync and error_cards.append(card)
    message = "Some cards are not deactivated."
    return {
        "success": error_cards == [],
        "error_cards": error_cards,
        "message": message if error_cards else "Cards are deactivated.",
    }


def deactivate_staff_card(staff, staff_card=None):
    try:
        if staff_card:
            StaffCard.objects.filter(id=staff_card, is_active=True).update(is_active=False)
        else:
            StaffCard.objects.filter(staff=staff, is_active=True).update(is_active=False)
        return {"success": True, "message": "Card is deactivated."}
    except Exception:
        return {"success": False, "message": "Could not disconnect card, please try again !"}
