from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from main.models import Room


class BlockFloorsView(APIView):
    @check_perms(["main.view_room"])
    def get(self, request):
        data = Room.objects.block_floors(tenant=request.user.tenant)
        return Response(data)
