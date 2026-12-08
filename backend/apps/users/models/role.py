from typing import ClassVar, Optional, cast
from uuid import UUID

from django.contrib.auth.models import Permission
from django.db import models
from django.db.models import Q, UniqueConstraint
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel
from users.querysets.role import RoleQuerySet


class Role(BaseModel):
    name = models.CharField(max_length=255, help_text=_("Name of the role"))
    tenant = models.ForeignKey(
        "main.Tenant",
        models.CASCADE,
        related_name="roles",
        help_text=_("Tenant (hotel/property) this role belongs to"),
        null=True,
        blank=True,
    )
    permissions = models.ManyToManyField(
        Permission,
        verbose_name=_("permissions"),
        blank=True,
        help_text=_("Specific permissions granted to this role"),
    )
    dashboards = models.ManyToManyField(
        "main.Dashboard",
        blank=True,
        related_name="roles",
        help_text=_("Dashboards shown to users of this role"),
    )
    additional_info = models.JSONField(
        null=True,
        blank=True,
        help_text=_("Additional role configuration stored as JSON"),
    )

    objects: ClassVar[RoleQuerySet] = cast(RoleQuerySet, RoleQuerySet.as_manager())

    tenant_id: Optional[UUID]

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "role"
        verbose_name_plural = "roles"
        db_table = "users_roles"
        constraints: ClassVar = [
            UniqueConstraint(
                fields=["name", "tenant"],
                condition=Q(tenant__isnull=False),
                name="unique_role_name_tenant",
            ),
            UniqueConstraint(
                fields=["name"],
                condition=Q(tenant__isnull=True),
                name="unique_role_name_no_tenant",
            ),
        ]
        ordering = ("-created_at",)
