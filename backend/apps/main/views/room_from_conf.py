from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from main.serializers.room_from_conf import RoomFromConfSerializer


class RoomFromConfListView(APIView):
    @extend_schema(request=RoomFromConfSerializer)
    @check_perms(["main.add_roomfromconf"])
    def post(self, request):
        serializer = RoomFromConfSerializer(data=request.data, context={"tenant": request.user.tenant})
        serializer.is_valid(raise_exception=True)
        result = serializer.save()
        return Response(result)
