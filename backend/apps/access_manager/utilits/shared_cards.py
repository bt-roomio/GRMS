"""Cards shared by the stays of one multi-room PMS reservation.

A guest booked into several rooms gets one `Guest` row per room, and the PMS hands them the same
card or PIN for all of them, so one card can be active for several stays at once (only stays of the
same reservation, see `GuestQuerySet.reservation_siblings`). Revoking it from one stay must leave it
on the devices another stay still opens: its own door lock, but also the public spaces they share.
"""

from collections import defaultdict
from typing import Iterable

from access_manager.models import GuestCard
from access_manager.utilits.dispatch_card_rpc import dispatch_card_rpc
from main.models import Guest
from main.utils.access_context import get_guest_access_context


def devices_needed_elsewhere(card_numbers: Iterable[str], guests: Iterable[Guest]) -> dict[str, set[str]]:
    """Map each card to the ids of the devices other active, unblocked stays still need it on.

    `guests` are the stays losing the card (checked out, blocked, moved); cards nobody else holds
    are left out of the result.
    """
    guests = list(guests)
    card_numbers = set(card_numbers)
    if not guests or not card_numbers:
        return {}

    holders = (
        GuestCard.objects.filter(
            card__number__in=card_numbers,
            # Scheduled tasks pass guests of every tenant at once. A number held in another tenant
            # is a different card, but its devices never match this one's, so keying by number is safe.
            card__tenant_id__in={guest.tenant_id for guest in guests},
            is_active=True,
            is_blocked=False,
            guest__is_active=True,
        )
        .exclude(guest__in=guests)
        .select_related("card", "guest", "guest__room")
    )

    holders_by_card: dict[str, list[Guest]] = defaultdict(list)
    for guest_card in holders:
        holders_by_card[guest_card.card.number].append(guest_card.guest)

    return {
        number: {str(device.id) for device in get_guest_access_context(holder_guests)["devices"]}
        for number, holder_guests in holders_by_card.items()
    }


def cards_to_revoke(device_id, card_numbers: Iterable[str], needed: dict[str, set[str]]) -> list[str]:
    """The cards of `card_numbers` that may be removed from `device_id`, given `devices_needed_elsewhere()`."""
    device_id = str(device_id)
    return [number for number in card_numbers if device_id not in needed.get(number, ())]


def revoke_guest_cards_from_devices(
    guests: Iterable[Guest], devices, card_numbers: Iterable[str] | None, release=True, **rpc_kwargs
) -> list:
    """Remove the `guests`' cards from `devices`, keeping each one where another stay still needs it.

    With `release` (the guests lose the cards for good: check-out, key delete) their rows of the cards
    kept elsewhere are deactivated here, see `release_shared_cards()`. `rpc_kwargs` go to every
    `dispatch_card_rpc()` call; returns its results, one per device written to.
    """
    guests = list(guests)
    card_numbers = list(card_numbers or [])
    needed = devices_needed_elsewhere(card_numbers, guests)
    results = []
    for device in devices:
        device_cards = cards_to_revoke(device.id, card_numbers, needed)
        if card_numbers and not device_cards:
            continue
        results.append(dispatch_card_rpc(str(device.id), device_cards, 0, **rpc_kwargs))
    if release:
        release_shared_cards(guests, needed, user=rpc_kwargs.get("user"), source=rpc_kwargs.get("source"))
    return results


def release_shared_cards(guests: Iterable[Guest], needed: dict[str, set[str]], user=None, source=None) -> None:
    """Deactivate the `guests`' rows of the cards that stay on some devices for another stay.

    A row is otherwise deactivated by the answer of a device that dropped the card, and a device kept
    for the other stay (a room both share, say) never answers for it: the row would stay active and
    the card would look assigned to the departed guest for good.
    """
    if not needed:
        return
    for guest_card in GuestCard.objects.filter(guest__in=list(guests), card__number__in=needed, is_active=True):
        guest_card.is_active = False
        guest_card.is_blocked = False
        guest_card.updated_by_id = user
        guest_card.updated_source = source
        guest_card.save(update_fields=["is_active", "is_blocked", "updated_at", "updated_by", "updated_source"])
