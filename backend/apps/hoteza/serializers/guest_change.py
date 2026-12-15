import logging

from hoteza.utils.exception import JsonValidationError

from rest_framework import serializers

from main.models import Guest, Room, Tenant
from main.serializers.guest import GuestMoveRoomSerializer
from services.utils.const import HOTEZA

logger = logging.getLogger(__name__)


class GuestChangeSerializer(serializers.Serializer):
    hotelId = serializers.CharField()
    roomNumber = serializers.CharField()
    guestName = serializers.CharField()
    oldRoom = serializers.CharField(allow_null=True, allow_blank=True)
    guestFirstName = serializers.CharField()
    guestTitle = serializers.CharField(allow_null=True, allow_blank=True)
    pmsRegNum = serializers.CharField()
    departureDateTS = serializers.CharField()
    guestLanguage = serializers.CharField(allow_null=True, allow_blank=True)
    roomShare = serializers.CharField()
    swapFlag = serializers.CharField()
    profileNum = serializers.CharField(allow_null=True, allow_blank=True)

    # Guest fields a change writes onto the stay
    UPDATED_FIELDS = ("name", "lastname", "title", "language", "check_out")

    def validate_departureDateTS(self, value):
        # Same handling as CheckInSerializer: an int timestamp, seconds or milliseconds
        try:
            value = int(value)
            return value // 1000 if value > 1e12 else value
        except Exception:
            raise JsonValidationError({"result": 9, "message": "Invalid departureDateTS format!"})

    @staticmethod
    def convert_fields(attrs):
        ret = {
            "hotelId": "hotel_id",
            # Same mapping as CheckInSerializer and the FIAS payloads, so a change does not swap the names
            "guestName": "name",
            "guestFirstName": "lastname",
            "oldRoom": "old_room",
            "roomNumber": "room_number",
            "arrivalDateTS": "check_in",
            "departureDateTS": "check_out",
            "guestTitle": "title",
            "pmsRegNum": "pms_reg_num",
            "guestLanguage": "language",
            "roomShare": "room_share",
            "swapFlag": "swap_flag",
            "profileNum": "profile_num",
        }
        return {ret[key]: value for key, value in attrs.items() if key in ret}

    def validate(self, attrs):
        attrs = self.convert_fields(attrs)

        # Validate tenant
        tenant = Tenant.objects.filter(
            integration__integrator=HOTEZA,
            integration__hotel_id=attrs.get("hotel_id"),
            integration__enable=True,
            integration__is_active=True,
        ).first()
        if not tenant:
            raise JsonValidationError({"result": 9, "message": "Your hotelId not registered!"})

        # Validate room
        room = Room.objects.filter(tenant=tenant, number=attrs["room_number"]).first()
        if not room:
            raise JsonValidationError({"result": 9, "message": f"Room {attrs['room_number']} not found!"})
        attrs["room"] = room
        # Validate old room
        old_room = (
            Room.objects.filter(tenant=tenant, number=attrs["old_room"]).first() if attrs.get("old_room") else None
        )
        if attrs["old_room"] and not old_room:
            raise JsonValidationError({"result": 9, "message": f"Room {attrs['old_room']} not found!"})
        attrs["old_room"] = old_room

        attrs["tenant"] = tenant
        return attrs

    def create(self, validated_data):
        tenant = validated_data["tenant"]
        room = validated_data["room"]
        old_room = validated_data.get("old_room")
        pms_reg_num = validated_data.get("pms_reg_num")
        stays = Guest.objects.of_reservation(tenant.id, pms_reg_num)
        if not stays.exists():
            raise JsonValidationError({"result": 9, "message": "There is no guest with pms_reg_num!"})

        # A reservation may hold several rooms (one Guest each): only the stay this change is about is
        # touched, the other rooms get changes of their own from the PMS.
        guests = []
        if old_room:
            in_old_room = list(stays.filter(room=old_room))
            guests = self._named(in_old_room, validated_data) or in_old_room
            # Only the moved stays: in a swap within the reservation the target room still holds the other one
            self._move(guests, old_room, room)

        if not guests:
            guests = list(Guest.objects.of_reservation_in_room(tenant.id, pms_reg_num, room))
            if not guests:
                raise JsonValidationError(
                    {"result": 9, "message": f"There is no guest with pms_reg_num in room {room.number}!"}
                )
            # A single-room reservation GRMS still has in another room: move it here, as the PMS says
            if guests[0].room_id != room.id:
                self._move(guests, guests[0].room, room)

        fields = {key: validated_data[key] for key in self.UPDATED_FIELDS if key in validated_data}
        if len(guests) > 1:
            named = self._named(guests, validated_data)
            if named:
                guests = named
            else:
                # The message carries one person, it must not be stamped onto every stay sharing the room
                fields = {key: value for key, value in fields.items() if key == "check_out"}

        for guest in guests:
            for key, value in fields.items():
                setattr(guest, key, value)
            guest.save(update_fields=list(fields))
        return guests

    @staticmethod
    def _named(guests, validated_data):
        """The stays among `guests` of the person the message names."""
        return [
            guest
            for guest in guests
            if guest.name == validated_data.get("name") and guest.lastname == validated_data.get("lastname")
        ]

    @staticmethod
    def _move(guests, from_room, to_room):
        guests = list(guests)
        if not guests:
            return
        if from_room is None:
            logger.warning("Guest change: cannot move guests %s without a room", [str(g.id) for g in guests])
            return
        serializer = GuestMoveRoomSerializer(
            guests,
            data={"from_room": from_room.id, "to_room": to_room.id},
            context={"source": Guest.SOURCE.HOTEZA},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
