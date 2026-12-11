from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from main.serializers.knx_from_conf import KnxDeviceFromConfSerializer


class KnxDeviceFromConfListView(APIView):
    @extend_schema(request=KnxDeviceFromConfSerializer, responses=KnxDeviceFromConfSerializer)
    def post(self, request):
        serializer = KnxDeviceFromConfSerializer(data=request.data, context={"tenant": request.user.tenant})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
