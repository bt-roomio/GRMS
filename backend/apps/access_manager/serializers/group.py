from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from access_manager.models import Group, GroupPublicSpace, GroupRoom, TypeChoices
from access_manager.serializers.group_room import SimpleGroupPublicSpaceSerializer, SimpleGroupRoomSerializer
from access_manager.utilits.task_trigger import card_public_space, card_room
from core.utils.serializers import ValidatorSerializer
from main.models import PublicSpace, Room
from users.serializers.user import SimpleUserSerializer


@extend_schema_field(serializers.ChoiceField(choices=[choice.name for choice in TypeChoices]))
class TypeChoiceField(serializers.Field):
    """
    A read/write field that:
      - on input: accepts the enum *name* ("ENGINEERING") and converts it to its integer (3)
      - on output: takes the integer stored in the model and returns the enum name ("ENGINEERING").
    """

    def to_internal_value(self, data):
        if not isinstance(data, str):
            raise serializers.ValidationError(
                f"Invalid type for group_type. Expected string choice, got {type(data).__name__}."
            )

        try:
            return TypeChoices[data].value
        except KeyError:
            valid_names = ", ".join([choice.name for choice in TypeChoices])
            raise serializers.ValidationError(f'"{data}" is not a valid choice. Valid options are: {valid_names}.')

    def to_representation(self, value):
        try:
            return TypeChoices(value).name
        except ValueError:
            return value


class SimpleGroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = Group
        fields = ("id", "name")


class TimeHourMinuteField(serializers.TimeField):
    def to_representation(self, value):
        if value is None:
            return value
        return value.strftime("%H:%M")


class GroupSerializer(serializers.ModelSerializer):
    is_active = serializers.BooleanField(default=True, read_only=True)
    created_by = SimpleUserSerializer(read_only=True)
    rooms_ids = serializers.PrimaryKeyRelatedField(many=True, queryset=Room.objects.all(), write_only=True)
    rooms = SimpleGroupRoomSerializer(source="group_room", read_only=True, many=True)
    public_spaces_ids = serializers.PrimaryKeyRelatedField(
        many=True, queryset=PublicSpace.objects.all(), write_only=True
    )
    public_spaces = SimpleGroupPublicSpaceSerializer(source="group_public_space", read_only=True, many=True)
    group_type = TypeChoiceField()
    start_time = TimeHourMinuteField()
    end_time = TimeHourMinuteField()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["count_staff"] = instance.count_staff if hasattr(instance, "count_staff") else 0
        return data

    def create(self, validated_data):
        rooms = validated_data.pop("rooms_ids")
        public_spaces = validated_data.pop("public_spaces_ids")

        instance = super().create(validated_data)

        for room in rooms:
            GroupRoom.objects.create(group=instance, room=room)
            card_room(instance.id, room.id, action="connect")

        for public_space in public_spaces:
            GroupPublicSpace.objects.create(group=instance, public_space=public_space)
            card_public_space(instance.id, public_space.id, action="connect")

        return instance

    def update(self, instance, validated_data):
        rooms = validated_data.pop("rooms_ids", None) if validated_data.get("rooms_ids") else []
        public_spaces = validated_data.pop("public_spaces_ids", None) if validated_data.get("public_spaces_ids") else []

        current_rooms = set(instance.group_room.values_list("room_id", flat=True))
        new_rooms = set(room.id for room in rooms)

        current_public_spaces = set(instance.group_public_space.values_list("public_space_id", flat=True))
        new_public_spaces = set(public_space.id for public_space in public_spaces)

        rooms_to_remove = current_rooms - new_rooms
        public_spaces_to_remove = current_public_spaces - new_public_spaces

        instance = super().update(instance, validated_data)

        for room_id in rooms_to_remove:
            card_room(instance.id, room_id, action="disconnect")

        instance.group_room.filter(room_id__in=rooms_to_remove).delete()

        for room in rooms:
            GroupRoom.objects.get_or_create(group=instance, room=room)
            card_room(instance.id, room.id, action="connect")

        for public_space_id in public_spaces_to_remove:
            card_public_space(instance.id, public_space_id, action="disconnect")

        instance.group_public_space.filter(public_space_id__in=public_spaces_to_remove).delete()

        for public_space in public_spaces:
            GroupPublicSpace.objects.get_or_create(group=instance, public_space=public_space)
            card_public_space(instance.id, public_space.id, action="connect")

        return instance

    class Meta:
        model = Group
        fields = (
            "id",
            "created_at",
            "created_by",
            "name",
            "group_type",
            "tenant",
            "rooms_ids",
            "rooms",
            "public_spaces_ids",
            "public_spaces",
            "week_days",
            "start_time",
            "end_time",
            "expiry_date",
            "is_active",
            "additional_info",
        )


class GroupFilterParams(ValidatorSerializer):
    SORT_FIELDS = (
        "name",
        "-name",
        "start_time",
        "-start_time",
        "end_time",
        "-end_time",
        "created_by",
        "-created_by",
    )

    page = serializers.IntegerField(default=1)
    size = serializers.IntegerField(default=50)
    search_field = serializers.ChoiceField(choices=("name",), required=False)
    search_value = serializers.CharField(required=False)
    sort_by = serializers.ListField(child=serializers.ChoiceField(choices=SORT_FIELDS), required=False)


class GroupQuickFilterParams(GroupFilterParams):
    page = None
    size = None
    sort_by = None
    search_field = None
