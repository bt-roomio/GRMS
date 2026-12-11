from admin_panel.utils.scope import scoped_groups

from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from core.schema import paginated
from core.utils.pagination import pagination
from core.utils.permission import IsSuperUser
from main.models import TenantGroup
from main.serializers.tenant_group import (
    CreateTenantGroupSerializer,
    TenantGroupFilterParams,
    TenantGroupSerializer,
    UpdateTenantGroupSerializer,
)
from main.services.tenant_provisioning import dissolve_tenant_group
from users.models import User


class AdminTenantGroupListView(APIView):
    permission_classes = (IsSuperUser,)

    @extend_schema(parameters=[TenantGroupFilterParams], responses=paginated(TenantGroupSerializer))
    def get(self, request):
        params = TenantGroupFilterParams.check(request.query_params)
        queryset = scoped_groups(request).list(
            sort_by=params.get("sort_by"),
            search_field=params.get("search_field"),
            search_value=params.get("search_value"),
        )
        serializer = TenantGroupSerializer(queryset, many=True)
        data = pagination(queryset, serializer, params.get("page"), params.get("size"))
        return Response(data)

    @extend_schema(request=CreateTenantGroupSerializer, responses={201: TenantGroupSerializer})
    def post(self, request):
        if request.user.tenant_group_id:
            raise PermissionDenied("A chain admin cannot create another chain.")
        serializer = CreateTenantGroupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        group = serializer.save()
        return Response(TenantGroupSerializer(group).data, 201)


class AdminTenantGroupDetailView(APIView):
    permission_classes = (IsSuperUser,)

    @extend_schema(responses=TenantGroupSerializer)
    def get(self, request, group_id):
        group = get_object_or_404(scoped_groups(request).count_tenants(), pk=group_id)
        user = User.objects.active().filter(tenant_group=group, is_superuser=True).order_by("date_joined").first()
        return Response(TenantGroupSerializer(group, context={"user": user}).data)

    @extend_schema(request=UpdateTenantGroupSerializer, responses=TenantGroupSerializer)
    def put(self, request, group_id):
        group = get_object_or_404(scoped_groups(request).count_tenants(), pk=group_id)
        serializer = UpdateTenantGroupSerializer(group, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        user = User.objects.active().filter(tenant_group=group, is_superuser=True).order_by("date_joined").first()
        return Response(TenantGroupSerializer(group, context={"user": user}).data)

    def delete(self, request, group_id):
        if request.user.tenant_group_id:
            raise PermissionDenied("A chain admin cannot delete their own chain.")
        dissolve_tenant_group(get_object_or_404(TenantGroup, pk=group_id))
        return Response({}, 204)
