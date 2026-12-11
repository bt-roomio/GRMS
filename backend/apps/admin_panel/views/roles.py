from admin_panel.utils.scope import get_scoped_tenant_or_404

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import IsSuperUser
from users.models import Role
from users.serializers.role import RoleSimpleSerializer


class AdminTenantRolesView(APIView):
    permission_classes = (IsSuperUser,)

    @extend_schema(responses=RoleSimpleSerializer(many=True))
    def get(self, request, tenant_id):
        get_scoped_tenant_or_404(request, tenant_id)
        queryset = Role.objects.filter(tenant_id=tenant_id).prefetch_related("permissions", "dashboards")
        serializer = RoleSimpleSerializer(queryset, many=True)
        return Response(serializer.data)
