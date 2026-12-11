from drf_spectacular.utils import extend_schema
from rest_framework.generics import get_object_or_404
from rest_framework.views import APIView, Response

from core.schema import paginated
from core.utils.pagination import pagination
from core.utils.perform_request import with_tenant
from core.utils.permission import check_perms
from main.models import DevicePublicSpaces, PublicSpace
from main.serializers.public_space import PublicSpaceFilterParams, PublicSpaceSerializer


class PublicSpaceListView(APIView):
    @extend_schema(parameters=[PublicSpaceFilterParams], responses=paginated(PublicSpaceSerializer))
    @check_perms(["main.view_publicspace"])
    def get(self, request):
        params = PublicSpaceFilterParams.check(request.GET)
        queryset = PublicSpace.objects.list(  # pyright: ignore
            tenant_id=request.user.tenant_id,
            sort_by=params.get("sort_by", []),  # pyright: ignore
            search_field=params.get("search_field"),  # pyright: ignore
            search_value=params.get("search_value"),  # pyright: ignore
            accessible_for_guest=params.get("accessible_for_guest", None),
            status=params.get("status", None),
        )
        serializer = PublicSpaceSerializer(queryset, many=True)
        try:
            data = pagination(queryset, serializer, params.get("page"), params.get("size"))  # pyright: ignore
            return Response(data)
        except Exception:
            return Response({"message": "Internal server error"}, status=500)

    @extend_schema(request=PublicSpaceSerializer, responses={201: PublicSpaceSerializer})
    @check_perms(["main.add_publicspace"])
    def post(self, request):
        data = with_tenant(request)
        serializer = PublicSpaceSerializer(data=data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data, 201)


class PublicSpaceDetailView(APIView):
    @extend_schema(responses=PublicSpaceSerializer)
    @check_perms(["main.view_publicspace"])
    def get(self, request, pk):
        queryset = PublicSpace.objects.with_status().filter(tenant_id=request.user.tenant_id)  # pyright: ignore
        instance = get_object_or_404(queryset, pk=pk)
        serializer = PublicSpaceSerializer(instance)
        return Response(serializer.data)

    @extend_schema(request=PublicSpaceSerializer, responses=PublicSpaceSerializer)
    @check_perms(["main.change_publicspace"])
    def put(self, request, pk):
        data = with_tenant(request)
        instance = get_object_or_404(PublicSpace, id=pk, tenant_id=request.user.tenant_id)
        serializer = PublicSpaceSerializer(instance, data=data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @check_perms(["main.delete_publicspace"])
    def delete(self, request, pk):
        instance = get_object_or_404(PublicSpace, id=pk, tenant_id=request.user.tenant_id)
        DevicePublicSpaces.objects.filter(public_space=instance).delete()
        instance.delete()
        return Response({}, 204)
