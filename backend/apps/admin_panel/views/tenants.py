from admin_panel.utils.scope import scoped_group_id, scoped_tenants
from django.db.models import Prefetch
from django.http import Http404

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.schema import paginated
from core.utils.pagination import pagination
from core.utils.permission import IsSuperUser
from main.models import Device, Tenant
from main.serializers.tenant import CreateTenantSerializer, TenantFilterParams, TenantSerializer, UpdateTenantSerializer


class AdminTenantListView(APIView):
    permission_classes = (IsSuperUser,)

    @extend_schema(parameters=[TenantFilterParams], responses=paginated(TenantSerializer))
    def get(self, request):
        params = TenantFilterParams.check(request.query_params)
        queryset = scoped_tenants(request).list(
            sort_by=params.get("sort_by"),
            search_field=params.get("search_field"),
            search_value=params.get("search_value"),
            group=params.get("group"),
        )
        serializer = TenantSerializer(queryset, many=True)
        data = pagination(queryset, serializer, params.get("page"), params.get("size"))
        return Response(data)

    @extend_schema(request=CreateTenantSerializer, responses={201: TenantSerializer})
    def post(self, request):
        data = request.data.copy()
        chain = scoped_group_id(request)
        if chain:
            data["group"] = str(chain)

        serializer = CreateTenantSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        tenant = serializer.save()
        return Response(TenantSerializer(tenant).data, 201)


class AdminTenantDetailView(APIView):
    permission_classes = (IsSuperUser,)

    @extend_schema(responses=TenantSerializer)
    def get(self, request, tenant_id):
        gateways = Device.objects.filter(
            tenant_id=tenant_id,
            is_active=True,
            additional_info__gateway=True,
        )
        tenant: Tenant | None = (
            scoped_tenants(request)
            .filter(id=tenant_id)
            .prefetch_related(Prefetch("device_set", gateways, "gateways"))
            .count_devices()
            .first()
        )
        if not tenant:
            raise Http404("No Tenant matches the given query.")
        serializer = TenantSerializer(tenant)
        return Response(serializer.data)

    @extend_schema(request=UpdateTenantSerializer, responses=TenantSerializer)
    def put(self, request, tenant_id):
        gateways = Device.objects.filter(
            tenant_id=tenant_id,
            is_active=True,
            additional_info__gateway=True,
        )
        tenant: Tenant | None = (
            scoped_tenants(request)
            .filter(id=tenant_id)
            .prefetch_related(Prefetch("device_set", gateways, "gateways"))
            .count_devices()
            .first()
        )
        if not tenant:
            raise Http404("No Tenant matches the given query.")
        serializer = UpdateTenantSerializer(tenant, data=request.data, partial=True, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(TenantSerializer(tenant).data)
