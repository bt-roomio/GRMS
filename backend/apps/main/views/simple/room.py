from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from core.utils.views import TenantCachedMixin
from main.models import Room
from main.serializers.room import RoomQuickFilterParams


class RoomQuickListView(TenantCachedMixin, APIView):
    cache_key_prefix = "rooms"

    def get_data(self, tenant_id, **kwargs):
        return list(
            Room.objects.quick_list(
                tenant=tenant_id,
                search_value=kwargs.get("search_value"),
            ).values("id", "number", "floor", "block")
        )

    # RoomQuickFilterParams inherits the full room filter, but only search_value is used here.
    @extend_schema(parameters=[OpenApiParameter("search_value", str)])
    @check_perms(["main.view_room"])
    def get(self, request):
        params = RoomQuickFilterParams.check(request.GET)
        data = self.get_cached_data(str(request.user.tenant_id), **params)
        return Response(data)
