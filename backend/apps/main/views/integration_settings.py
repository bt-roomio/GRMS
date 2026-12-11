from drf_spectacular.utils import extend_schema
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from main.models import Tenant
from main.serializers.integration_settings import IntegrationSettingsSerializer


class IntegrationSettingsDetailView(APIView):
    @extend_schema(responses=IntegrationSettingsSerializer)
    @check_perms(["main.view_integrationsettings"])
    def get(self, request):
        instance = get_object_or_404(Tenant, id=request.user.tenant_id)
        serializer = IntegrationSettingsSerializer(instance)
        return Response(serializer.data)

    @extend_schema(request=IntegrationSettingsSerializer, responses=IntegrationSettingsSerializer)
    @check_perms(["main.change_integrationsettings"])
    def put(self, request):
        instance = get_object_or_404(Tenant, id=request.user.tenant_id)
        serializer = IntegrationSettingsSerializer(instance, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
