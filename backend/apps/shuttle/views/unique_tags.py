from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from shuttle.models import AttributeKv, TsKvLatest
from shuttle.serializers.unique_tags import UniqueTagsFilterParams


class UniqueTagsView(APIView):
    @extend_schema(parameters=[UniqueTagsFilterParams])
    @check_perms(["shuttle.view_tskvlatest"])
    def get(self, request):
        params = UniqueTagsFilterParams.check(request.query_params)
        tenant_id = request.user.tenant_id

        if params["tag_type"] == "telemetry":
            keys = TsKvLatest.objects.unique_keys_by_tenant(tenant_id, tag_name=params.get("tag_name"))
        else:
            keys = AttributeKv.objects.unique_keys_by_tenant(
                tenant_id, params["attribute_scope"], tag_name=params.get("tag_name")
            )

        return Response({"count": keys.count(), "results": list(keys)})
