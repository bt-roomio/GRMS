import logging
import random

from drf_spectacular.utils import extend_schema
from rest_framework.generics import get_object_or_404
from rest_framework.views import APIView, Response

from access_manager.models import Card
from access_manager.serializers.card import CardFilterParams, CardSerializer, DisconnectCardSerializer
from access_manager.tasks.unplug_card import unplug
from core.schema import paginated
from core.utils.pagination import pagination
from core.utils.perform_request import with_tenant
from core.utils.permission import check_perms

logger = logging.getLogger(__name__)


class CardListView(APIView):
    @extend_schema(parameters=[CardFilterParams], responses=paginated(CardSerializer))
    @check_perms(["access_manager.view_card"])
    def get(self, request):
        params = CardFilterParams.check(request.GET)
        queryset = Card.objects.list(  # pyright: ignore
            tenant_id=request.user.tenant_id,
            sort_by=params.get("sort_by", []),  # pyright: ignore
            search_field=params.get("search_field"),  # pyright: ignore
            search_value=params.get("search_value"),  # pyright: ignore
            staff_id=params.get("staff_id"),
            is_pwd=params.get("is_pwd"),
        )
        serializer = CardSerializer(queryset, many=True)
        data = pagination(queryset, serializer, params.get("page"), params.get("size"))  # pyright: ignore
        return Response(data)

    @extend_schema(request=CardSerializer, responses={201: CardSerializer})
    @check_perms(["access_manager.add_card"])
    def post(self, request):
        data = with_tenant(request)
        if not data.get("is_pwd"):
            data["number"] = random.randint(1, 99999999)
        serializer = CardSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data, 201)


class CardDetailView(APIView):
    @extend_schema(responses=CardSerializer)
    @check_perms(["access_manager.view_card"])
    def get(self, request, pk):
        instance = get_object_or_404(Card, pk=pk, tenant_id=request.user.tenant_id)
        serializer = CardSerializer(instance)
        return Response(serializer.data)

    @extend_schema(request=CardSerializer, responses=CardSerializer)
    @check_perms(["access_manager.change_card"])
    def put(self, request, pk):
        data = with_tenant(request)
        instance = get_object_or_404(Card, id=pk, tenant_id=request.user.tenant_id)
        serializer = CardSerializer(instance, data=data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @check_perms(["access_manager.delete_card"])
    def delete(self, request, pk):
        instance = get_object_or_404(Card, id=pk, tenant_id=request.user.tenant_id)
        unplug.delay(str(instance.id), str(request.user.id))
        return Response({"message": "Card deletion started."}, 202)


class DisconnectCardView(APIView):
    @extend_schema(request=DisconnectCardSerializer)
    def post(self, request):
        serializer = DisconnectCardSerializer(data=request.data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        result = serializer.save()
        status_code = 200 if result.get("success", True) else 400
        return Response(result, status=status_code)
