from django.contrib.auth.models import Permission

from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from core.utils.constants import UI_PERMISSIONS
from users.models import Role, User


def apply_claims(token, user):
    """Stamp the claims every GRMS token is expected to carry."""
    tenant_id = user.tenant_id

    token["email"] = user.email
    token["tenant_id"] = str(tenant_id) if tenant_id else None
    token["tenant_group_admin"] = bool(user.tenant_group_id)
    token["is_superuser"] = user.is_superuser

    return token


def build_tokens_for(user):
    """
    Issue a claim-carrying token pair outside the login flow.

    Claims are stamped on the refresh token so `TokenRefreshView` copies them onto
    every derived access token instead of quietly dropping them on rotation.
    """
    grant_admin_permissions(user)
    refresh = RefreshToken.for_user(user)
    apply_claims(refresh, user)

    return {"access": str(refresh.access_token), "refresh": str(refresh)}


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        apply_claims(token, user)

        if user.is_superuser:
            set_perms_superuser(user)
        grant_admin_permissions(user)

        return token

    def validate(self, attrs):
        email = attrs.get("email")
        if email:
            attrs["email"] = email.lower()
        return super().validate(attrs)


class CustomTokenRefreshSerializer(TokenRefreshSerializer):
    def validate(self, attrs):
        # simplejwt 5.5 loads the token's user with objects.get() and lets DoesNotExist through,
        # so a refresh token of a deleted user (e.g. after delete_tenant) would be a 500, not a 401.
        try:
            return super().validate(attrs)
        except User.DoesNotExist as exc:
            raise AuthenticationFailed(self.error_messages["no_active_account"], "no_active_account") from exc


def grant_admin_permissions(user):
    """
    Keep the user's admin roles holding every permission and UI section, so ones added
    since show up on the next login.
    """
    roles = user.roles.admins()
    roles.grant_all_permissions()
    roles.grant_all_ui_permissions()


def set_perms_superuser(user):
    role, _ = Role.objects.get_or_create(name="Super user", tenant=None)
    all_permissions = Permission.objects.all()
    role.permissions.add(*all_permissions)
    role.additional_info = {"ui_permissions": UI_PERMISSIONS}
    role.save()

    user.roles.add(role)
    return user
