from drf_spectacular.utils import extend_schema
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from core.schema import paginated
from core.utils.pagination import pagination
from core.utils.permission import check_perms
from main.models import GlobalSettingsTemplate, Room
from main.serializers.global_settings_template import (
    ApplyGlobalSettingsTemplateResponseSerializer,
    ApplyGlobalSettingsTemplateSerializer,
    GlobalSettingsRoomFilterParams,
    GlobalSettingsRoomSerializer,
    GlobalSettingsTemplateFilterParams,
    GlobalSettingsTemplateSerializer,
)
from main.services.global_settings import apply_template

TAGS = ["Main, Global Settings"]


class GlobalSettingsTemplateListView(APIView):
    @extend_schema(
        responses=paginated(GlobalSettingsTemplateSerializer), parameters=[GlobalSettingsTemplateFilterParams]
    )
    @check_perms(["main.view_globalsettingstemplate"])
    def get(self, request):
        params = GlobalSettingsTemplateFilterParams.check(request.query_params)
        queryset = GlobalSettingsTemplate.objects.filter(tenant=request.user.tenant).list(
            sort_by=params.get("sort_by"),
            search_field=params.get("search_field"),
            search_value=params.get("search_value"),
        )
        serializer = GlobalSettingsTemplateSerializer(queryset, many=True)
        return Response(pagination(queryset, serializer, params.get("page"), params.get("size")))

    @extend_schema(request=GlobalSettingsTemplateSerializer, responses={201: GlobalSettingsTemplateSerializer})
    @check_perms(["main.add_globalsettingstemplate"])
    def post(self, request):
        serializer = GlobalSettingsTemplateSerializer(data=request.data, context={"tenant": request.user.tenant})
        serializer.is_valid(raise_exception=True)
        serializer.save(tenant=request.user.tenant, created_by=request.user, updated_by=request.user)
        return Response(serializer.data, 201)


class GlobalSettingsTemplateDetailView(APIView):
    @extend_schema(responses=GlobalSettingsTemplateSerializer)
    @check_perms(["main.view_globalsettingstemplate"])
    def get(self, request, pk):
        instance = get_object_or_404(GlobalSettingsTemplate, pk=pk, tenant=request.user.tenant)
        return Response(GlobalSettingsTemplateSerializer(instance).data)

    @extend_schema(request=GlobalSettingsTemplateSerializer, responses=GlobalSettingsTemplateSerializer)
    @check_perms(["main.change_globalsettingstemplate"])
    def put(self, request, pk):
        instance = get_object_or_404(GlobalSettingsTemplate, pk=pk, tenant=request.user.tenant)
        serializer = GlobalSettingsTemplateSerializer(
            instance, data=request.data, context={"tenant": request.user.tenant}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return Response(serializer.data)

    @check_perms(["main.delete_globalsettingstemplate"])
    def delete(self, request, pk):
        get_object_or_404(GlobalSettingsTemplate, pk=pk, tenant=request.user.tenant).delete()
        return Response({}, 204)


class GlobalSettingsRoomListView(APIView):
    @extend_schema(parameters=[GlobalSettingsRoomFilterParams], responses=GlobalSettingsRoomSerializer(many=True))
    @check_perms(["main.view_room", "main.view_globalsettingstemplate"])
    def get(self, request):
        params = GlobalSettingsRoomFilterParams.check(request.query_params)
        rows = list(
            Room.objects.global_settings(
                tenant=request.user.tenant,
                room_types=params.get("room_types"),
                blocks=params.get("blocks"),
                search_field=params.get("search_field"),
                search_value=params.get("search_value"),
            )
        )
        templates = GlobalSettingsRoomSerializer.templates_of_rows(rows, request.user.tenant)
        return Response(GlobalSettingsRoomSerializer(rows, many=True, context={"templates": templates}).data)


class ApplyGlobalSettingsTemplateView(APIView):
    @extend_schema(
        request=ApplyGlobalSettingsTemplateSerializer, responses=ApplyGlobalSettingsTemplateResponseSerializer
    )
    @check_perms(["main.view_globalsettingstemplate", "shuttle.add_attributerpc"])
    def post(self, request):
        params = ApplyGlobalSettingsTemplateSerializer.check(request.data, context={"tenant": request.user.tenant})
        devices = apply_template(params["template_id"], params["room_ids"])
        return Response({"devices": devices})
