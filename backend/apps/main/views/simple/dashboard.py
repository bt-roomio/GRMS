from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from core.utils.views import TenantCachedMixin
from main.models import Dashboard
from main.serializers.dashboard import DashboardQuickFilterParams


class DashboardQuickListView(TenantCachedMixin, APIView):
    cache_key_prefix = "dashboards"

    def get_data(self, tenant_id, **kwargs):
        return list(
            Dashboard.objects.quick_list(
                tenant_id=tenant_id,
                search_value=kwargs.get("search_value"),
            ).values("id", "title")
        )

    @extend_schema(parameters=[DashboardQuickFilterParams])
    @check_perms(["main.view_dashboard"])
    def get(self, request):
        params = DashboardQuickFilterParams.check(request.GET)
        data = self.get_cached_data(str(request.user.tenant_id), **params)
        return Response(data)
