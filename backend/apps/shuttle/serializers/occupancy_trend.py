from zoneinfo import ZoneInfo, available_timezones

from django.conf import settings
from django.utils import timezone

from rest_framework import serializers

from core.utils.serializers import ValidatorSerializer
from shuttle.services.occupancy_trend import DEFAULT_PERIOD, MAX_DAYS, PERIOD_DAYS, OccupancyTrendQuery, get_last_night


class OccupancyTrendParams(ValidatorSerializer):
    """Settings of the widget. Unknown rooms and room types are ignored: a saved dashboard outlives them."""

    period = serializers.ChoiceField(choices=tuple(PERIOD_DAYS), default=DEFAULT_PERIOD)
    date_from = serializers.DateField(allow_null=True, default=None)
    date_to = serializers.DateField(allow_null=True, default=None)
    room_types = serializers.ListField(child=serializers.UUIDField(), default=list)
    rooms = serializers.ListField(child=serializers.UUIDField(), default=list)
    excluded_rooms = serializers.ListField(child=serializers.UUIDField(), default=list)
    timezone = serializers.CharField(required=False)

    @classmethod
    def to_query(cls, data, tenant_id) -> OccupancyTrendQuery:
        return OccupancyTrendQuery(tenant_id=tenant_id, **cls.check(data=data or {}))

    def validate_timezone(self, value):
        if value not in available_timezones():
            raise serializers.ValidationError("Unknown time zone.")
        return value

    def validate(self, attrs):
        if attrs["room_types"] and attrs["rooms"]:
            raise serializers.ValidationError({"rooms": "Select either room types or rooms, not both."})
        attrs["tz"] = ZoneInfo(attrs.pop("timezone", None) or settings.TIME_ZONE)
        self._validate_dates(attrs["date_from"], attrs["date_to"], get_last_night(timezone.now(), attrs["tz"]))
        return attrs

    @staticmethod
    def _validate_dates(date_from, date_to, last_night):
        if date_from is None:
            if date_to is not None:
                raise serializers.ValidationError({"date_from": "Set the start date too."})
            return
        if date_from > last_night:
            raise serializers.ValidationError({"date_from": "The night of the start date is not over yet."})
        last = min(date_to or last_night, last_night)
        if date_from > last:
            raise serializers.ValidationError({"date_to": "The end date is before the start date."})
        if (last - date_from).days >= MAX_DAYS:
            raise serializers.ValidationError({"date_from": f"Select at most {MAX_DAYS} days."})


class OccupancySerializer(serializers.Serializer):
    # Of the rooms whose state is known; null if there are none
    percent = serializers.FloatField(allow_null=True)
    amount = serializers.IntegerField(allow_null=True)
    total = serializers.IntegerField()
    no_data = serializers.IntegerField()


class OccupancyPointSerializer(OccupancySerializer):
    date = serializers.DateField()


class OccupancyRoomTypeSerializer(serializers.Serializer):
    # null: rooms without a type
    id = serializers.UUIDField(allow_null=True)
    title = serializers.CharField(allow_null=True)
    current = OccupancySerializer()
    points = OccupancyPointSerializer(many=True)


class OccupancyTrendSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    current = OccupancySerializer()
    points = OccupancyPointSerializer(many=True)
    room_types = OccupancyRoomTypeSerializer(many=True)
