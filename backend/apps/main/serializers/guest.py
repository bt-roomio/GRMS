import logging
from typing import ClassVar

from rest_framework import serializers

from access_manager.utilits.dispatch_card_rpc import dispatch_card_rpc
from access_manager.utilits.move_guest_cards import move_guest_cards
from access_manager.utilits.shared_cards import revoke_guest_cards_from_devices
from core.utils.serializers import ValidatorSerializer
from main.models import Guest, Room
from main.utils.access_context import get_guest_access_context
from main.utils.actor import actor_from_context, actor_id

logger = logging.getLogger(__name__)


class SimpleGuestSerializer(serializers.ModelSerializer):
    class Meta:
        model = Guest
        fields = ("id", "name", "lastname")


class GuestMoveRoomFilterParams(ValidatorSerializer):
    from_room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())
    to_room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())


class GuestMoveRoomSerializer(serializers.Serializer):
    to_room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())
    from_room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())

    def update(self, instance, validated_data):
        from_room = validated_data.pop("from_room")
        to_room = validated_data.pop("to_room")

        guests = list(instance)
        old_guest_context = get_guest_access_context(guests)

        for guest in guests:
            guest.room = to_room
            guest.save()
        # Both rooms are recomputed after the move so from_room gets Check-out and to_room Check-in
        to_room.save(update_fields=["state"])
        from_room.refresh_from_db()
        from_room.save(update_fields=["state"])

        source, user = actor_from_context(self.context)
        move_guest_cards(
            guests, old_guest_context, get_guest_access_context(guests), source=source, user=actor_id(user)
        )

        return guests


class GuestSerializer(serializers.ModelSerializer):
    """
    Check-in/check-out marks are taken from context: "source" (Guest.SOURCE, defaults to ROOMIO)
    and "user" (the acting user, omitted for integrations).
    """

    status = serializers.ChoiceField(choices=Guest.STATUS.choices, read_only=True)

    def _actor(self):
        return actor_from_context(self.context)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["room"] = str(instance.room_id) if instance.room_id else None
        return data

    def validate_room(self, value):
        tenant_id = self.context.get("tenant_id")
        if value and value.tenant_id != tenant_id:
            raise serializers.ValidationError("Room does not found.")
        return value

    def create(self, validated_data):
        if validated_data.get("is_active", True) and not validated_data.get("is_reservation", False):
            validated_data["check_in_source"], validated_data["check_in_by"] = self._actor()
        try:
            instance = super().create(validated_data)
            room = instance.room
            if room:
                room.save(update_fields=["state"])
            return instance
        except Exception as e:
            logger.warning(e)
            raise

    def update(self, instance: Guest, validated_data):
        logger.info("Updating Guest %s with data: %s", instance.id, validated_data)
        deactivate_result = {"success": True}

        access_context = get_guest_access_context(instance)

        old_room_id = instance.room_id
        new_room = validated_data.get("room")
        room_changed = "room" in validated_data and (new_room.id if new_room else None) != old_room_id

        # An extension moves an existing check-out later. A guest without one has nothing
        # to extend: its blocked cards were blocked by hand, not by auto_block.
        new_checkout = validated_data.get("check_out")
        if new_checkout and instance.check_out and new_checkout > instance.check_out:
            blocked_guest_cards = access_context.get("blocked_guest_cards")
            if blocked_guest_cards:
                for device in access_context.get("devices"):  # ty: ignore
                    _ = dispatch_card_rpc(
                        str(device.id), access_context.get("blocked_cards"), 1, guest_id=str(instance.id)
                    )
                blocked_guest_cards.update(is_blocked=False)

        if validated_data.get("is_active") is False:
            # Closing a stay does not change what it was: a reservation becomes cancelled, not checked out
            validated_data["is_reservation"] = instance.is_reservation

        room_to_update = None
        checked_out = False
        if "is_reservation" in validated_data:
            room_to_update = instance.room
            if instance.is_reservation and validated_data["is_reservation"] is False:
                instance.mark_checked_in(*self._actor())

        if isinstance(validated_data.get("is_active"), bool) and not validated_data.get("is_active"):
            logger.info("Deactivating Guest %s", instance.id)
            room = instance.room
            devices = access_context.get("devices", [])
            cards = access_context.get("cards")
            source, actor = self._actor()
            results = revoke_guest_cards_from_devices(
                [instance], devices, cards, user=actor_id(actor), guest_id=str(instance.id), source=source
            )
            for result in results:
                not result.get("success") and deactivate_result.update({"success": False})

            if room and len(room.guests.filter(is_active=True, is_reservation=False)) <= 1:
                room_to_update = room
                checked_out = True

            self._deactivate_result = deactivate_result
            instance.mark_checked_out(*self._actor())

        updated = super().update(instance, validated_data)

        if room_changed:
            # Recomputed only now that the guest is saved in the new room: the state is derived from
            # the rooms' active guests, so doing it earlier would leave both rooms in their old state.
            for room in Room.objects.filter(id__in=[new_room and new_room.id, old_room_id]):
                room.save(update_fields=["state"])
            if updated.is_active:
                source, actor = self._actor()
                move_guest_cards(
                    updated, access_context, get_guest_access_context(updated), source=source, user=actor_id(actor)
                )

        if room_to_update:
            logger.info("Updating Room %s state to Available", room_to_update.id)
            if checked_out:
                room_to_update.save_after_check_out()
            else:
                room_to_update.save(update_fields=["state"])
            self.context["deactivate_results"] = deactivate_result

        return updated

    class Meta:
        model = Guest
        fields = (
            "id",
            "created_at",
            "name",
            "lastname",
            "gender",
            "nationality",
            "language",
            "title",
            "birthday",
            "is_active",
            "is_reservation",
            "status",
            "room",
            "check_in",
            "check_out",
            "auto_check_out",
            "reservation_number",
            "additional_info",
            "check_in_by",
            "check_in_source",
            "check_out_by",
            "check_out_source",
        )
        read_only_fields = ("check_in_by", "check_in_source", "check_out_by", "check_out_source")
        extra_kwargs: ClassVar = {
            "check_in": {"required": True},
            "check_out": {"required": True},
            "is_active": {"default": True},
            "is_reservation": {"default": False},
        }


class GuestFilterParams(ValidatorSerializer):
    SORT_FIELDS = (
        "created_at",
        "-created_at",
        "name",
        "-name",
        "lastname",
        "-lastname",
        "gender",
        "-gender",
        "nationality",
        "-nationality",
        "check_in",
        "-check_in",
    )

    page = serializers.IntegerField(default=1)
    size = serializers.IntegerField(default=50)
    room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all(), required=False)
    sort_by = serializers.ListField(child=serializers.ChoiceField(choices=SORT_FIELDS), default=[], required=False)
    room_state = serializers.ChoiceField(choices=(Room.CHECKEDIN, Room.RESERVED), default=Room.CHECKEDIN)

    def validate(self, attrs):
        STATE_MAP = {name: num for num, name in Room.STATE}

        if "room_state" in attrs:
            attrs["room_state"] = STATE_MAP[attrs["room_state"]]
        return super().validate(attrs)


class GuestQuickFilterParams(GuestFilterParams):
    page = None
    size = None
    sort_by = None
    search_field = None
    search_value = serializers.CharField(required=False)


class GuestCheckoutParams(ValidatorSerializer):
    room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())
