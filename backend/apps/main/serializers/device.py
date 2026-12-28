import logging

from rest_framework import serializers

from access_manager.models import NeedSyncDevice
from alarms.constants import ATTR_GATEWAY_ACTIVE, ATTR_NOTIFY_ON_OFFLINE
from alarms.services.attributes import set_server_attribute
from core.utils.random_letter import get_random_letter
from core.utils.serializers import ValidatorSerializer
from main.models import Device, DeviceCredentials, Tenant
from main.serializers.device_credentials import DeviceCredentialsSerializer
from main.serializers.device_profile import SimpleDeviceProfileSerializer
from main.utils.has_roomio_node import has_roomio_node
from shuttle.models import AttributeKv
from shuttle.services.state_history import record_state_history

logger = logging.getLogger(__name__)


class SimpleDeviceSerializer(serializers.ModelSerializer):
    public_spaces = serializers.SerializerMethodField()
    room_obj = serializers.SerializerMethodField()
    need_sync = serializers.SerializerMethodField()

    @staticmethod
    def _resolve_room(instance):
        if instance.room_id:
            return instance.room
        return instance.as_door_lock_room if hasattr(instance, "as_door_lock_room") else None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["device_profile"] = str(instance.device_profile_id)
        data["tenant"] = str(instance.tenant_id)
        room = self._resolve_room(instance)
        data["room"] = str(room.id) if room else None
        return data

    def get_public_spaces(self, obj) -> list[str]:
        public_spaces = [dps.public_space.name for dps in getattr(obj, "prefetched_device_public_spaces", [])]
        return public_spaces

    def get_room_obj(self, obj) -> dict | None:
        from main.serializers.room import SimpleRoomSerializer

        if self.context.get("exclude_room_obj", True):
            return None
        room = self._resolve_room(obj)
        return SimpleRoomSerializer(room).data if room else None

    def get_need_sync(self, obj) -> bool | None:
        if hasattr(obj, "need_sync"):
            return obj.need_sync
        if self.context.get("need_sync", False):
            return NeedSyncDevice.objects.filter(device=obj, need_sync=True).exists()
        return None

    class Meta:
        model = Device
        fields = (
            "id",
            "created_at",
            "name",
            "status",
            "type",
            "tenant",
            "room",
            "room_obj",
            "device_profile",
            "label",
            "additional_info",
            "device_data",
            "public_spaces",
            "external_id",
            "need_sync",
        )


class DeviceSerializer(serializers.ModelSerializer):
    tenant = serializers.PrimaryKeyRelatedField(queryset=Tenant.objects.all(), required=False)
    credentials = serializers.PrimaryKeyRelatedField(queryset=DeviceCredentials.objects.all(), required=False)
    public_spaces = serializers.SerializerMethodField(read_only=True)
    as_door_lock_room = serializers.UUIDField(read_only=True)
    # Write-through onto the ``notifyOnOffline`` server attribute the offline
    # alarm rule filters on. The front end keeps an ordinary boolean toggle and
    # the rule keeps an ordinary condition — no extra column, the TB way.
    notify_on_offline = serializers.BooleanField(required=False)

    def to_representation(self, instance):
        from main.serializers.room import SimpleRoomSerializer

        data = super().to_representation(instance)
        data["notify_on_offline"] = self.get_notify_on_offline(instance)
        data["credentials"] = (
            DeviceCredentialsSerializer(instance=instance.credentials).data
            if hasattr(instance, "credentials")
            else None
        )
        data["device_profile"] = SimpleDeviceProfileSerializer(instance.device_profile).data
        data["room"] = SimpleRoomSerializer(instance.room).data if instance.room_id else None
        return data

    def get_public_spaces(self, instance) -> list[dict]:
        from main.serializers.public_space import SimplePublicSpaceSerializer

        rel_mgr = getattr(instance, "device_public_spaces", None)
        if rel_mgr is None:
            return []
        qs = rel_mgr.select_related("public_space")
        return [SimplePublicSpaceSerializer(space.public_space).data for space in qs]

    def get_notify_on_offline(self, instance):
        prefetched = getattr(instance, "notify_attrs", None)
        attribute = (
            next(iter(prefetched), None)
            if prefetched is not None
            else instance.attribute_kvs.filter(
                attribute_type=AttributeKv.SERVER_SCOPE,
                attribute_key=ATTR_NOTIFY_ON_OFFLINE,
            ).first()
        )
        # Devices predating the toggle are notified about; the migration writes
        # the attribute for them, this is only the belt to that braces.
        return True if attribute is None or attribute.bool_v is None else bool(attribute.bool_v)

    def create(self, validated_data):
        if validated_data.get("additional_info", {}).get("roomio_node") and has_roomio_node(
            validated_data.get("tenant_id")
        ):
            raise serializers.ValidationError({"detail": "You already have a device with a 'roomio_node'."})

        notify_on_offline = validated_data.pop("notify_on_offline", True)

        instance = super().create(validated_data)
        DeviceCredentials.objects.create(
            device=instance,
            credentials_id=get_random_letter(32),
            credentials_type="ACCESS_TOKEN",
        )
        set_server_attribute(instance.id, ATTR_NOTIFY_ON_OFFLINE, notify_on_offline)
        # The offline rule reads ``gatewayActive`` as an ordinary filter, and a
        # missing attribute makes that filter false. A device with no gateway
        # would otherwise never be able to raise the alarm at all; the watchdog
        # takes the flag over from here.
        gateway_active = set_server_attribute(instance.id, ATTR_GATEWAY_ACTIVE, True)
        record_state_history([gateway_active], gateway_active.last_update_ts)
        return instance

    def update(self, instance, validated_data):
        if validated_data.get("additional_info", {}).get("roomio_node") and has_roomio_node(
            validated_data.get("tenant_id"), instance.id
        ):
            raise serializers.ValidationError({"detail": "You already have a device with a 'roomio_node'."})

        notify_on_offline = validated_data.pop("notify_on_offline", None)
        old_room_id = instance.room_id if instance.pk else None

        updated_instance = super().update(instance, validated_data)

        if notify_on_offline is not None:
            set_server_attribute(updated_instance.id, ATTR_NOTIFY_ON_OFFLINE, notify_on_offline)

        new_room_id = updated_instance.room_id

        if old_room_id != new_room_id and new_room_id and updated_instance.is_active and updated_instance.status:
            self._register_cards_for_room(new_room_id)

        return updated_instance

    def _register_cards_for_room(self, room_id):
        from access_manager.models import GroupRoom
        from access_manager.utilits.task_trigger import card_room

        try:
            group_rooms = GroupRoom.objects.filter(room_id=room_id, group__is_active=True).select_related("group")
            for group_room in group_rooms:
                try:
                    card_room(group_id=group_room.group_id, room_id=room_id, action="connect")
                except Exception:
                    logger.exception("Error registering cards for group %s to room %s", group_room.group_id, room_id)

        except Exception:
            logger.exception("Error in _register_cards_for_room for room %s", room_id)

    class Meta:
        model = Device
        fields = (
            "id",
            "created_at",
            "name",
            "status",
            "type",
            "tenant",
            "room",
            "as_door_lock_room",
            "public_spaces",
            "device_profile",
            "label",
            "additional_info",
            "device_data",
            "external_id",
            "credentials",
            "notify_on_offline",
        )


class DeviceFilterParams(ValidatorSerializer):
    SORT_FIELDS = (
        "created_at",
        "-created_at",
        "name",
        "-name",
        "status",
        "-status",
        "device_profile",
        "-device_profile",
        "gateway",
        "-gateway",
    )

    page = serializers.IntegerField(default=1)
    size = serializers.IntegerField(default=50)
    search_field = serializers.ChoiceField(choices=("name", "device_profile__name", "label"), required=False)
    search_value = serializers.CharField(required=False)
    name = serializers.CharField(required=False)
    status = serializers.BooleanField(allow_null=True, required=False)
    device_profile = serializers.UUIDField(required=False)
    sort_by = serializers.ListField(child=serializers.ChoiceField(choices=SORT_FIELDS), required=False)


class DeviceQuickFilterParams(DeviceFilterParams):
    page = None
    size = None
    name = None
    status = None
    device_profile = serializers.CharField(required=False)
    search_field = None
    sort_by = None


class GatewayListSerializer(serializers.ModelSerializer):
    total_connectors = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = Device
        fields = ("id", "name", "total_connectors", "status")

    def _attrs(self, obj: Device) -> dict:
        return {a.attribute_key: a for a in obj.attribute_kvs.all()}

    def get_total_connectors(self, obj: Device) -> int:
        m = self._attrs(obj)
        a = (m.get("active_connectors") or {}).get_value if m.get("active_connectors") else []
        i = (m.get("inactive_connectors") or {}).get_value if m.get("inactive_connectors") else []
        return len(a or []) + len(i or [])

    def get_status(self, obj: Device) -> bool:
        m = self._attrs(obj)
        v = m.get("active").get_value if m.get("active") else False
        if isinstance(v, str):
            return v.strip().lower() in {"1", "true", "yes", "on"}
        return bool(v)
