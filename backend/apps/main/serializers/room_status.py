from rest_framework import serializers


class RoomLiveStatusSerializer(serializers.Serializer):
    available = serializers.IntegerField()
    checkedin = serializers.IntegerField()
    offline = serializers.IntegerField()
    dnd = serializers.IntegerField()
    mur = serializers.IntegerField()
    occupied = serializers.IntegerField()
    ac_on_off = serializers.IntegerField(source="ac-on-off")
