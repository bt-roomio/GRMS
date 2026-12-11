from drf_spectacular.utils import extend_schema
from rest_framework.generics import get_object_or_404
from rest_framework.views import APIView, Response

from core.utils.permission import check_perms
from main.models import Tenant
from main.serializers.alarm_settings import AlarmSettingsSerializer


class AlarmSettingsDetailView(APIView):
    @extend_schema(responses=AlarmSettingsSerializer)
    @check_perms(["main.view_alarmsettings"])
    def get(self, request):
        instance = get_object_or_404(Tenant, id=request.user.tenant_id)
        serializer = AlarmSettingsSerializer(instance)
        return Response(serializer.data)

    @extend_schema(request=AlarmSettingsSerializer, responses=AlarmSettingsSerializer)
    @check_perms(["main.view_alarmsettings"])
    def put(self, request):
        instance = get_object_or_404(Tenant, id=request.user.tenant_id)
        serializer = AlarmSettingsSerializer(instance, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)
