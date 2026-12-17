from drf_spectacular.utils import extend_schema
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from main.models import Device, PublicSpace, Room
from services.serializers.lockkeys import (
    PublicSpaceLockKeySerializer,
    RoomLockKeySerializer,
)
from services.utils.permissions import DoorLockPermission
from shuttle.views.json_rpc import prepare_mqtt_request


class LockKeyDoorsListView(APIView):
    permission_classes = (DoorLockPermission,)

    @extend_schema(responses=RoomLockKeySerializer(many=True))
    def get(self, request):
        rooms = Room.objects.by_tenant(request.tenant).door_lock_devices()
        public_spaces = PublicSpace.objects.filter(tenant=request.tenant).door_lock_devices()  # ty: ignore
        rooms_data = RoomLockKeySerializer(rooms, many=True).data
        public_spaces_data = PublicSpaceLockKeySerializer(public_spaces, many=True).data
        return Response([*rooms_data, *public_spaces_data])


class LockKeyDoorOpenView(APIView):
    permission_classes = (DoorLockPermission,)

    def post(self, _, space_id):
        device = get_object_or_404(Device, pk=space_id)
        result = prepare_mqtt_request(device, "unlock", {}, 33)
        return Response(result)
