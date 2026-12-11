from django.contrib.auth.models import Permission

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import check_perms
from users.serializers.role import PermissionsSerializer

HIDDEN_PERMS = [
    "session",
    "logentry",
    "taskresult",
    "groupresult",
    "contenttype",
    "chordcounter",
    "periodictask",
    "periodictasks",
    "tskvdictionary",
    "solarschedule",
    "clockedschedule",
    "crontabschedule",
    "intervalschedule",
    "devicecredentials",
]


class PermissionsListView(APIView):
    @extend_schema(responses=PermissionsSerializer(many=True))
    @check_perms(["auth.view_permission"])
    def get(self, request):
        instance = Permission.objects.exclude(content_type__model__in=HIDDEN_PERMS).order_by("id")
        serializer = PermissionsSerializer(instance, many=True)
        return Response(serializer.data)
