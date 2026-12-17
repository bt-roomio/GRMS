from admin_panel.utils.scope import scoped_tenants

from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.permission import IsSuperUser
from users.models import User
from users.serializers.jwt_token import build_tokens_for


class ImpersonateView(APIView):
    permission_classes = (IsSuperUser,)

    def post(self, request, user_id):
        # A chain admin may only step into users of their own chain. An unpinned
        # superuser reaches everyone, hotel-less accounts (other superusers, chain
        # admins) included — filtering by tenant alone would silently drop those.
        reachable = User.objects.active()
        if not request.user.is_unscoped_superuser:
            reachable = reachable.filter(tenant__in=scoped_tenants(request))
        user = get_object_or_404(reachable, id=user_id)
        return Response(build_tokens_for(user))
