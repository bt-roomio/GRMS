from django.db import IntegrityError, transaction

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from core.schema import paginated
from core.utils.pagination import pagination
from core.utils.permission import check_perms
from services.models import MappingProfile
from services.serializers.mapping import (
    MappingProfileFilterSerializer,
    MappingProfileSerializer,
    MappingProfileWriteSerializer,
    race_error,
)


class MappingProfileListView(APIView):
    @extend_schema(parameters=[MappingProfileFilterSerializer], responses=paginated(MappingProfileSerializer))
    @check_perms(["services.view_mappingprofile"])
    def get(self, request):
        params = MappingProfileFilterSerializer.parse(request.query_params)
        queryset = MappingProfile.objects.list(
            request.user.tenant_id,
            params.search,
            params.integrator,
            params.scope,
            params.room_type,
            params.device,
            params.sort_by,
        )
        serializer = MappingProfileSerializer(queryset, many=True)
        data = pagination(queryset, serializer, params.page, params.size)
        return Response(data)

    @extend_schema(request=MappingProfileWriteSerializer, responses={201: MappingProfileSerializer})
    @check_perms(["services.add_mappingprofile"])
    def post(self, request):
        tenant_id = request.user.tenant_id
        serializer = MappingProfileWriteSerializer(data=request.data, context={"tenant_id": tenant_id})
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                instance = serializer.save(tenant_id=tenant_id, created_by=request.user)
        except IntegrityError as exc:
            raise race_error(exc) from exc
        return Response(MappingProfileSerializer(instance).data, status=status.HTTP_201_CREATED)


class MappingProfileDetailView(APIView):
    """A tenant reads, changes and deletes only its own mapping profiles."""

    def get_own_object(self, request, pk):
        return get_object_or_404(MappingProfile.objects.by_tenant(request.user.tenant_id).with_rules(), pk=pk)

    @extend_schema(responses=MappingProfileSerializer)
    @check_perms(["services.view_mappingprofile"])
    def get(self, request, pk):
        return Response(MappingProfileSerializer(self.get_own_object(request, pk)).data)

    @extend_schema(request=MappingProfileWriteSerializer, responses=MappingProfileSerializer)
    @check_perms(["services.change_mappingprofile"])
    def put(self, request, pk):
        tenant_id = request.user.tenant_id
        try:
            with transaction.atomic():
                # Saves of one profile run one after another: two at once would each keep their rules.
                profiles = MappingProfile.objects.by_tenant(tenant_id).select_for_update()
                instance = get_object_or_404(profiles, pk=pk)
                serializer = MappingProfileWriteSerializer(instance, request.data, context={"tenant_id": tenant_id})
                serializer.is_valid(raise_exception=True)
                instance = serializer.save(updated_by=request.user)
        except IntegrityError as exc:
            raise race_error(exc) from exc
        return Response(MappingProfileSerializer(self.get_own_object(request, instance.pk)).data)

    @check_perms(["services.delete_mappingprofile"])
    def delete(self, request, pk):
        self.get_own_object(request, pk).delete()  # integrations using it fall back to GRMS values
        return Response(status=status.HTTP_204_NO_CONTENT)
