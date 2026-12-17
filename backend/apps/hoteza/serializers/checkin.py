import logging

from hoteza.utils.exception import JsonValidationError

from rest_framework import serializers

from access_manager.tasks.send_rpc import send_rpc_request
from access_manager.utilits.card_activate import activate_guest_card
from access_manager.utilits.need_sync import need_sync
from access_manager.utilits.pin_to_card import pin_to_card_number
from core.utils.date import unix_to_datetime
from main.models import Guest, Room, Tenant
from main.serializers.guest import GuestSerializer
from main.utils.access_context import get_guest_access_context
from services.models import Integration
from services.utils.const import HOTEZA

logger = logging.getLogger(__name__)


class CheckInSerializer(serializers.Serializer):
    hotelId = serializers.CharField(required=False)
    tenantId = serializers.CharField(required=False)
    roomNumber = serializers.CharField()
    guestName = serializers.CharField()
    guestFirstName = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    guestTitle = serializers.CharField(allow_null=True, allow_blank=True)
    pmsRegNum = serializers.CharField()
    arrivalDateTS = serializers.CharField()
    departureDateTS = serializers.CharField()
    guestLanguage = serializers.CharField(allow_null=True, allow_blank=True)
    roomShare = serializers.CharField()
    swapFlag = serializers.CharField()
    nopost = serializers.CharField()
    profileNum = serializers.CharField(allow_null=True, allow_blank=True)
    pin = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    def validate_arrivalDateTS(self, value):
        try:
            return unix_to_datetime(int(value))
        except (TypeError, ValueError, OverflowError):
            raise JsonValidationError({"result": 9, "message": "Invalid arrivalDateTS format!"})

    def validate_departureDateTS(self, value):
        try:
            return unix_to_datetime(int(value))
        except (TypeError, ValueError, OverflowError):
            raise JsonValidationError({"result": 9, "message": "Invalid departureDateTS format!"})

    @staticmethod
    def convert_fields(attrs):
        ret = {
            "hotelId": "hotel_id",
            "tenantId": "tenant_id",
            "guestFirstName": "lastname",
            "guestName": "name",
            "roomNumber": "room_number",
            "arrivalDateTS": "check_in",
            "departureDateTS": "check_out",
            "guestTitle": "title",
            "pmsRegNum": "pms_reg_num",
            "guestLanguage": "language",
            "roomShare": "room_share",
            "swapFlag": "swap_flag",
            "nopost": "no_post",
            "profileNum": "profile_num",
            "pin": "pin",
        }
        return {ret[key]: value for key, value in attrs.items() if key in ret}

    def validate(self, attrs):
        logger.info("CheckInSerializer validate called with attrs: %s", attrs)
        attrs = self.convert_fields(attrs)
        tenant = None
        if attrs.get("hotel_id"):
            tenant = Tenant.objects.filter(
                integration__integrator=HOTEZA,
                integration__hotel_id=attrs.get("hotel_id"),
                integration__enable=True,
                integration__is_active=True,
            ).first()

        if not tenant and attrs.get("tenant_id"):
            tenant = Tenant.objects.filter(id=attrs.get("tenant_id")).first()

        if not tenant:
            raise JsonValidationError({"result": 9, "message": f"Tenant not found! ({attrs.get('tenant_id')})"})
        logger.warning("Attr before val of pin: %s", attrs)

        if attrs.get("pin"):
            integration = Integration.objects.filter(tenant=tenant, integrator=HOTEZA, is_active=True).first()
            if integration and (integration.additional_info or {}).get("ignore_passcodes"):
                logger.info("Ignoring Hoteza passcode for tenant %s", tenant.id)
                attrs.pop("pin")

        logger.warning("Attr afteeeeeeer val of pin: %s", attrs)

        room = Room.objects.filter(tenant=tenant, number=attrs["room_number"]).first()
        if not room:
            raise JsonValidationError({"result": 9, "message": f"Room not found! ({attrs.get('room_number')})"})

        # A reservation may span several rooms: the PMS sends one check-in per room with the same
        # pms_reg_num, and each room gets a Guest of its own. A check-in for another room is therefore a
        # new stay, never a move (moves come as a guest change / FIAS datachange carrying the old room).
        guest = Guest.objects.of_reservation(tenant.id, attrs.get("pms_reg_num")).filter(room=room).first()
        logger.info("Existing guest found: %s", guest)

        if guest:
            # Check if any changes are needed, we need update existing guest
            has_changes = False

            # Compare basic fields
            if guest.name != attrs.get("name"):
                has_changes = True
            if guest.lastname != attrs.get("lastname"):
                has_changes = True
            if guest.check_in != attrs.get("check_in"):
                has_changes = True
            if guest.check_out != attrs.get("check_out"):
                has_changes = True
            if guest.language != attrs.get("language"):
                has_changes = True
            if guest.title != attrs.get("title"):
                has_changes = True

            # Compare additional_info fields
            guest_additional_info = guest.additional_info or {}
            if guest_additional_info.get("room_share") != attrs.get("room_share"):
                has_changes = True
            if guest_additional_info.get("swap_flag") != attrs.get("swap_flag"):
                has_changes = True
            if guest_additional_info.get("no_post") != attrs.get("no_post"):
                has_changes = True
            if guest_additional_info.get("profile_num") != attrs.get("profile_num"):
                has_changes = True

            if has_changes:
                attrs["existing_guest"] = guest
            else:
                raise JsonValidationError(
                    {"result": 0, "message": "Guest already exists with same data, no update needed."}
                )

        # Merged, not replaced: the room keeps whatever else its additional_info holds
        room.additional_info = {**(room.additional_info or {}), "swap_flag": attrs.get("swap_flag")}
        room.save()

        attrs["tenant"] = tenant
        attrs["room"] = room
        return attrs

    def create(self, validated_data):
        existing_guest = validated_data.pop("existing_guest", None)
        guest_serializer = GuestSerializer(context={"source": self.context.get("source", Guest.SOURCE.HOTEZA)})

        if existing_guest:
            try:
                existing_additional_info = existing_guest.additional_info or {}
                del validated_data["tenant"]
                room = validated_data.pop("room")
                # check_in/check_out are datetimes and model fields, not JSON extras.
                existing_additional_info.update(
                    {key: value for key, value in validated_data.items() if key not in ("check_in", "check_out")}
                )

                instance = guest_serializer.update(
                    existing_guest,
                    {
                        "lastname": validated_data.pop("lastname"),
                        "name": validated_data.pop("name"),
                        "check_in": validated_data.pop("check_in"),
                        "check_out": validated_data.pop("check_out"),
                        "room": room,
                        "language": validated_data.pop("language"),
                        "title": validated_data.pop("title"),
                        "additional_info": existing_additional_info,
                    },
                )
            except Exception:
                logger.exception("Error updating guest")
                raise JsonValidationError({"result": 9, "message": "Failed to update guest."})
        else:
            logger.info("Creating new guest with data: %s", validated_data)
            try:
                instance = guest_serializer.create(
                    {
                        "lastname": validated_data.pop("lastname"),
                        "name": validated_data.pop("name"),
                        "check_in": validated_data.pop("check_in"),
                        "check_out": validated_data.pop("check_out"),
                        "auto_check_out": False,
                        "room": validated_data.pop("room"),
                        "language": validated_data.pop("language"),
                        "title": validated_data.pop("title"),
                        "tenant": validated_data.pop("tenant"),
                        "additional_info": validated_data,
                    }
                )
            except Exception:
                logger.exception("Error creating guest")
                raise JsonValidationError({"result": 9, "message": "Failed to create guest."})

        logger.info("Guest check-in processed: %s", instance.name)

        pin = validated_data.get("pin") or None
        if pin:
            context = get_guest_access_context(instance)
            for device in context.get("devices", []):
                response = send_rpc_request(
                    device.id, [pin], 1, guest_id=str(instance.id), is_pwd=True, source=Guest.SOURCE.HOTEZA
                )
                if response and isinstance(response, dict) and not response.get("success"):
                    activate_guest_card(
                        [pin_to_card_number(pin)], device, instance, is_pwd=True, source=Guest.SOURCE.HOTEZA
                    )
                    need_sync(
                        [pin_to_card_number(pin)], device, 1, reason=response.get("message"), source=Guest.SOURCE.HOTEZA
                    )

        return instance
