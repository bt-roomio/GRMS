import logging

from admin_panel.utils.scope import get_scoped_user_or_404

from rest_framework.response import Response
from rest_framework.views import APIView

from core.utils.brute_force import unlock_account
from core.utils.permission import check_perms

logger = logging.getLogger("security")


class AdminUserLockView(APIView):
    """
    Lift an account lockout caused by wrong passwords.

    Access: anyone holding `users.add_user` (superusers have it implicitly).
    The scope is enforced by `get_scoped_user_or_404`: a regular user reaches
    only the staff of their own hotel, a chain admin only accounts of their own
    chain, and everything else is a 404, so the caller never learns those
    accounts exist.
    """

    @check_perms(["users.add_user"])
    def post(self, request, user_id):
        user = get_scoped_user_or_404(request, user_id)
        result = unlock_account(user.email)

        logger.warning(
            "Account unlocked: %s (by %s, ips=%s, keys=%s)",
            user.email,
            request.user.email,
            result["cleared_ips"],
            result["cleared_keys"],
        )

        return Response({"message": "Account unlocked.", **result})
