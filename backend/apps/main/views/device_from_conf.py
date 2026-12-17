from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from main.serializers.device_from_conf import DeviceFromConfSerializer


class DeviceFromConfListView(APIView):
    @extend_schema(request=DeviceFromConfSerializer, responses=DeviceFromConfSerializer)
    @check_perms(["main.add_devicefromconf"])
    def post(self, request):
        serializer = DeviceFromConfSerializer(data=request.data, context={"tenant": request.user.tenant})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
