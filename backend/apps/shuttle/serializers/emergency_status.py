from rest_framework import serializers

from core.utils.serializers import ValidatorSerializer


class EmergencyStatusFilterParams(ValidatorSerializer):
    delisting_devices = serializers.ListField(child=serializers.CharField(), required=False)
    devices = serializers.ListField(child=serializers.CharField(), required=False)
    keys = serializers.ListField(child=serializers.CharField())
    room_types = serializers.ListField(child=serializers.CharField(), required=False)
    data_type = serializers.ChoiceField(choices=["attribute", "telemetry"], required=True)
    attribute_scope = serializers.ChoiceField(
        choices=["CLIENT_SCOPE", "SERVER_SCOPE", "SHARED_SCOPE"],
        required=False,
        help_text="Required if data_type is 'attribute'",
    )


class EmergencyKeyValueSerializer(serializers.Serializer):
    key_name = serializers.CharField()
    ts = serializers.DateTimeField()
    value = serializers.JSONField(allow_null=True)


class EmergencyRoomSerializer(serializers.Serializer):
    number = serializers.CharField(allow_null=True)
    id = serializers.UUIDField(allow_null=True)


class EmergencyDeviceSerializer(serializers.Serializer):
    """A device in the ``list`` reply: the latest values of the requested keys."""

    device_id = serializers.UUIDField()
    device_name = serializers.CharField()
    room = EmergencyRoomSerializer()
    data = EmergencyKeyValueSerializer(many=True)


class EmergencyUpdateSerializer(serializers.Serializer):
    """A ``subscribe`` push: a new value of one key of one device."""

    device_id = serializers.UUIDField()
    room = serializers.CharField(allow_null=True, help_text="Room number")
    room_id = serializers.UUIDField(allow_null=True)
    data = EmergencyKeyValueSerializer(many=True)
