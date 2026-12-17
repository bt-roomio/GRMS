from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import IsSuperUser, check_perms
from main.models import Tenant
from main.serializers.tenant import TenantSerializer


class TenantListView(APIView):
    permission_classes = (IsSuperUser,)

    @extend_schema(responses=TenantSerializer(many=True))
    @check_perms(["main.view_tenant"])
    def get(self, request):
        tenants = Tenant.objects.all()
        serializer = TenantSerializer(tenants, many=True)
        return Response(serializer.data)
