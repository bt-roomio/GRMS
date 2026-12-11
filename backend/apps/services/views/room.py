from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.schema import paginated
from core.utils.pagination import pagination
from services.querysets.room import room_list
from services.serializers.room import RoomFilterSerializer, RoomSerializer
from services.utils.permissions import DoorLockPermission


class RoomListView(APIView):
    permission_classes = (DoorLockPermission,)

    @extend_schema(parameters=[RoomFilterSerializer], responses=paginated(RoomSerializer))
    def get(self, request):
        params = RoomFilterSerializer.parse(request.query_params)
        queryset = room_list(request.tenant, room_type=params.room_type, sort_by=params.sort_by)
        serializer = RoomSerializer(queryset, many=True)
        data = pagination(queryset, serializer, params.page, params.size)
        return Response(data)
