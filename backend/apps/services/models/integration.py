from typing import ClassVar, cast

from django.db import models
from django.db.models import Q, UniqueConstraint

from core.models import BaseModel, UpdateByModel
from services.querysets.integration import IntegrationQuerySet


class Integrator(UpdateByModel, BaseModel):
    id = None
    name = models.CharField(max_length=20, primary_key=True)
    client_id = models.CharField(max_length=100, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    additional_info = models.JSONField(null=True, blank=True)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ("-created_at",)


class Integration(UpdateByModel, BaseModel):
    integrator = models.ForeignKey("services.Integrator", models.CASCADE, to_field="name", db_column="integrator")
    description = models.TextField(null=True, blank=True)
    hotel_id = models.CharField(max_length=100, null=True, blank=True)
    access_token = models.CharField(max_length=100, null=True, blank=True, help_text="For KeyCards")
    additional_info = models.JSONField(null=True, blank=True)
    enable = models.BooleanField("enable", default=False, help_text="Designates whether this integration is enable.")
    is_active = models.BooleanField(
        "active",
        default=True,
        help_text="Designates whether this user should be treated as active. "
        "Unselect this instead of deleting accounts.",
    )
    tenant = models.ForeignKey("main.Tenant", models.CASCADE, "integration")
    mapping_profile = models.ForeignKey(
        "services.MappingProfile",
        models.SET_NULL,
        "integrations",
        null=True,
        blank=True,
        help_text="Converts tag values to the integrator's format; empty to exchange GRMS values as they are.",
    )

    objects: ClassVar[IntegrationQuerySet] = cast(IntegrationQuerySet, IntegrationQuerySet.as_manager())

    def __str__(self):
        return f"{self.integrator} ({self.tenant})"

    class Meta:
        db_table = "services_integration"
        ordering = ("id",)
        constraints: ClassVar[list] = [
            UniqueConstraint(
                "integrator",
                "tenant",
                condition=Q(is_active=True),
                name="unique_integration_integrator_tenant_is_active",
            ),
        ]
