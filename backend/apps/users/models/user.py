from typing import ClassVar, Optional
from uuid import UUID

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q, UniqueConstraint
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel, LowercaseEmailField, UUIDPrimaryKeyMixin
from users.querysets.user import UsersManager
from users.utils import tokens
from users.utils.fields import expires_hour


class User(UUIDPrimaryKeyMixin, AbstractUser):
    email = LowercaseEmailField(
        help_text=_("Email address used for authentication and communication"),
    )
    additional_info = models.JSONField(
        default=dict,
        blank=True,
        help_text=_("Additional user information stored as JSON"),
    )
    phone = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=_("User's phone number"),
    )
    tenant = models.ForeignKey(
        "main.Tenant",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="users",
        help_text=_("The tenant (hotel/property) this user belongs to"),
    )
    tenant_group = models.ForeignKey(
        "main.TenantGroup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
        help_text=_("Hotel chain this user manages. If set, the user may switch between all of its tenants."),
    )
    dashboards = models.ManyToManyField(
        "main.Dashboard",
        blank=True,
        related_name="users",
        help_text=_("Dashboards shown to this user on top of the ones granted by their roles."),
    )
    roles = models.ManyToManyField(
        "users.Role",
        verbose_name=_("roles"),
        blank=True,
        help_text=_("The roles this user belongs to. A user will get all permissions granted to each of their roles."),
        related_name="user_set",
        related_query_name="user",
    )

    username = None
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects: ClassVar[UsersManager] = UsersManager()

    tenant_id: Optional[UUID]
    tenant_group_id: Optional[UUID]

    @property
    def is_chain_admin(self) -> bool:
        """A superuser pinned to one hotel chain — powerful, but only inside that chain."""
        return self.is_superuser and self.tenant_group_id is not None

    @property
    def is_unscoped_superuser(self) -> bool:
        """A superuser with no chain pin: the only tier that reaches the whole system."""
        return self.is_superuser and self.tenant_group_id is None

    class Meta:
        db_table = "users_users"
        default_related_name = "users"
        constraints: ClassVar = [
            UniqueConstraint(
                Lower("email"),
                condition=Q(is_active=True),
                name="unique_user_email_is_active",
            ),
        ]


class ResetPassword(BaseModel):
    key = models.CharField(
        max_length=40,
        unique=True,
        help_text=_("Unique token for password reset"),
    )
    user = models.ForeignKey(
        User,
        models.CASCADE,
        help_text=_("User who requested the password reset"),
    )
    expires_at = models.DateTimeField(
        default=expires_hour,
        help_text=_("When the reset token expires"),
    )

    def save(self, *args, **kwargs):
        if not self.key:
            self.key = tokens.generate()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.key

    class Meta:
        db_table = "users_reset_password"
        ordering = ("id",)
