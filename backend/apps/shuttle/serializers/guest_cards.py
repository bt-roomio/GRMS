from rest_framework import serializers

from access_manager.models import GuestCard
from core.utils.serializers import ValidatorSerializer
from main.models import Room


class GuestCardSerializer(serializers.ModelSerializer):
    card_id = serializers.CharField(source="card.id")
    card_number = serializers.CharField(source="card.number")
    is_pwd = serializers.BooleanField(source="card.is_pwd")
    guest_name = serializers.SerializerMethodField()
    guest_check_in = serializers.DateTimeField(source="guest.check_in")
    guest_id = serializers.CharField(source="guest.id")
    need_to_sync = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    class Meta:
        model = GuestCard
        fields = [
            "card_id",
            "card_number",
            "is_pwd",
            "guest_name",
            "guest_check_in",
            "guest_id",
            "need_to_sync",
            "is_blocked",
            "created_at",
        ]

    def get_guest_name(self, obj) -> str:
        guest = obj.guest
        if guest.lastname:
            return f"{guest.name} {guest.lastname}"
        return guest.name

    def get_need_to_sync(self, obj) -> bool:
        return obj.card.needsyncdevice_set.filter(need_sync=True).exists()


class GuestCardFilterParams(ValidatorSerializer):
    SORT_FIELDS = (
        "created_at",
        "-created_at",
    )

    page = serializers.IntegerField(default=1)
    size = serializers.IntegerField(default=50)
    room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all())
    sort_by = serializers.ListField(child=serializers.ChoiceField(choices=SORT_FIELDS), required=False)
