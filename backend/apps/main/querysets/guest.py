from django.db.models import Q

from core.querysets.base_queryset import BaseQuerySet


class GuestQuerySet(BaseQuerySet):
    def list(self, tenant_id, room=None, room_state=None, sort_by=[], search_field=None, search_value=None):
        from main.models import Room

        query = self.filter(tenant_id=tenant_id, is_active=True)
        query = query.filter(room=room) if room else query

        if room_state and room_state == Room.CheckedIn:
            query = query.filter(is_active=True, is_reservation=False)
        if room_state and room_state == Room.Reserved:
            query = query.filter(is_active=True, is_reservation=True)

        if search_field and search_value:
            query = query.filter(Q(**{f"{search_field}__istartswith": search_value}))
        elif search_value:
            query = query.filter(
                Q(name__istartswith=search_value)
                | Q(lastname__istartswith=search_value)
                | Q(gender__istartswith=search_value)
            )

        return query.order_by(*sort_by)

    def quick_list(self, tenant_id, room=None, search_value=None):
        query = self.filter(tenant_id=tenant_id, is_active=True)
        if search_value:
            query = query.filter(
                Q(name__icontains=search_value)
                | Q(lastname__icontains=search_value)
                | Q(gender__icontains=search_value)
            )
        query = query.filter(room=room) if room else query
        return query

    def of_reservation(self, tenant_id, pms_reg_num):
        """Active stays booked by a PMS under `pms_reg_num`: one per room of a multi-room reservation."""
        if not pms_reg_num:
            return self.none()
        return self.filter(tenant_id=tenant_id, is_active=True, additional_info__pms_reg_num=pms_reg_num)

    def of_reservation_in_room(self, tenant_id, pms_reg_num, room):
        """The reservation's stays in `room`.

        When it has none there but occupies exactly one other room, those stays are returned instead:
        a single-room reservation is unambiguous even when GRMS and the PMS disagree on the room. A
        reservation spread over several rooms is not, and yields nothing. Neither does a room the
        reservation already had a stay in: once one room of a multi-room reservation is checked out, the
        rest sits in a single room too, and a retried or late message for the vacated room must not hit it.
        """
        stays = self.of_reservation(tenant_id, pms_reg_num)
        in_room = stays.filter(room=room)
        if in_room.exists():
            return in_room
        had_stay_here = self.filter(tenant_id=tenant_id, additional_info__pms_reg_num=pms_reg_num, room=room).exists()
        if not had_stay_here and len(set(stays.values_list("room_id", flat=True))) == 1:
            return stays
        return self.none()

    def reservation_siblings(self, guest):
        """The other active stays of `guest`'s PMS reservation whose dates overlap theirs.

        These are the stays allowed to share a card or PIN with `guest`. The date overlap keeps a stale
        stay out: PMSes recycle reservation numbers, so the number alone does not prove it is the same booking.
        """
        pms_reg_num = (guest.additional_info or {}).get("pms_reg_num")
        query = self.of_reservation(guest.tenant_id, pms_reg_num).exclude(id=guest.id)
        if guest.check_out:
            query = query.filter(Q(check_in__isnull=True) | Q(check_in__lt=guest.check_out))
        if guest.check_in:
            query = query.filter(Q(check_out__isnull=True) | Q(check_out__gt=guest.check_in))
        return query
