from zoneinfo import ZoneInfo, available_timezones

from django.conf import settings

from rest_framework import serializers

from core.utils.serializers import ValidatorSerializer
from main.models import Device
from shuttle.constants import AC_ON_OFF, Room_Temperature, Setpoint
from shuttle.services.ac_efficiency import PERIOD_DAY, PERIODS, AcEfficiencyQuery, Tags


class AcEfficiencyParams(ValidatorSerializer):
    """Settings of the widget. Unknown rooms and room types are ignored: a saved dashboard outlives them."""

    period = serializers.ChoiceField(choices=PERIODS, default=PERIOD_DAY)
    room_types = serializers.ListField(child=serializers.UUIDField(), default=list)
    rooms = serializers.ListField(child=serializers.UUIDField(), default=list)
    excluded_rooms = serializers.ListField(child=serializers.UUIDField(), default=list)
    only_checked_in = serializers.BooleanField(default=True)
    only_ac_on = serializers.BooleanField(default=True)
    ac_on_tag = serializers.CharField(default=AC_ON_OFF)
    setpoint_tag = serializers.CharField(default=Setpoint)
    room_temp_tag = serializers.CharField(default=Room_Temperature)
    outdoor_device = serializers.UUIDField(allow_null=True, default=None)
    outdoor_tag = serializers.CharField(allow_null=True, allow_blank=True, default=None)
    timezone = serializers.CharField(required=False)

    @classmethod
    def to_query(cls, data, tenant_id) -> AcEfficiencyQuery:
        params = cls.check(data=data or {}, context={"tenant_id": tenant_id})
        return AcEfficiencyQuery(
            tenant_id=tenant_id,
            tags=Tags(ac_on=params["ac_on_tag"], setpoint=params["setpoint_tag"], room_temp=params["room_temp_tag"]),
            period=params["period"],
            room_types=params["room_types"],
            rooms=params["rooms"],
            excluded_rooms=params["excluded_rooms"],
            only_checked_in=params["only_checked_in"],
            only_ac_on=params["only_ac_on"],
            outdoor_device_id=params["outdoor_device"],
            outdoor_tag=params["outdoor_tag"],
            tz=params["tz"],
        )

    def validate_timezone(self, value):
        if value not in available_timezones():
            raise serializers.ValidationError("Unknown time zone.")
        return value

    def validate(self, attrs):
        if attrs["room_types"] and attrs["rooms"]:
            raise serializers.ValidationError({"rooms": "Select either room types or rooms, not both."})
        if len({attrs["ac_on_tag"], attrs["setpoint_tag"], attrs["room_temp_tag"]}) < 3:
            raise serializers.ValidationError("AC ON, setpoint and room temperature must be different tags.")
        if bool(attrs["outdoor_device"]) != bool(attrs["outdoor_tag"]):
            raise serializers.ValidationError({"outdoor_tag": "Outdoor device and tag must be set together."})
        device_id = attrs["outdoor_device"]
        if device_id and not Device.objects.filter(id=device_id, tenant_id=self.context["tenant_id"]).exists():
            raise serializers.ValidationError({"outdoor_device": "Device not found."})
        attrs["tz"] = ZoneInfo(attrs.pop("timezone", None) or settings.TIME_ZONE)
        return attrs


class AcEfficiencyAveragesSerializer(serializers.Serializer):
    room_temp = serializers.FloatField(allow_null=True)
    setpoint = serializers.FloatField(allow_null=True)
    deviation = serializers.FloatField(allow_null=True)
    outdoor_temp = serializers.FloatField(allow_null=True)
    rooms = serializers.IntegerField()
    hours = serializers.FloatField()


class AcEfficiencyPointSerializer(AcEfficiencyAveragesSerializer):
    ts = serializers.DateTimeField()


class AcEfficiencySerializer(serializers.Serializer):
    period = serializers.ChoiceField(choices=PERIODS)
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    # False in the last message of a load; until then summary and points cover only the loaded buckets.
    loading = serializers.BooleanField()
    progress = serializers.IntegerField(min_value=0, max_value=100)
    summary = AcEfficiencyAveragesSerializer()
    points = AcEfficiencyPointSerializer(many=True)
