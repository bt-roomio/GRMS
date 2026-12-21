from typing import ClassVar, cast

from django.db import models
from django.db.models import CASCADE, SET_NULL, UniqueConstraint
from django.db.models.functions import Lower

from core.models import BaseModel, UpdateByModel
from main.querysets.tenant import TenantQuerySet
from main.querysets.tenant_group import TenantGroupQuerySet


class TenantGroup(UpdateByModel, BaseModel):
    """A hotel chain: groups several tenants under a single owner."""

    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[TenantGroupQuerySet] = cast(TenantGroupQuerySet, TenantGroupQuerySet.as_manager())

    def __str__(self) -> str:
        return self.title

    class Meta:
        db_table = "main_tenant_group"
        ordering = ("-created_at",)
        constraints: ClassVar = [UniqueConstraint(Lower("title"), name="unique_tenant_group_title")]


class Tenant(UpdateByModel, BaseModel):
    title = models.CharField(max_length=255, null=True, blank=True)
    tenant_profile = models.ForeignKey("main.TenantProfile", CASCADE)
    group = models.ForeignKey("main.TenantGroup", SET_NULL, "tenants", null=True, blank=True)
    phone = models.CharField(max_length=255, null=True, blank=True)
    email = models.EmailField(max_length=255, null=True, blank=True)
    address = models.CharField(null=True, blank=True)
    address2 = models.CharField(null=True, blank=True)
    city = models.CharField(max_length=255, null=True, blank=True)
    country = models.CharField(max_length=255, null=True, blank=True)
    region = models.CharField(max_length=255, null=True, blank=True)
    state = models.CharField(max_length=255, null=True, blank=True)
    postal_code = models.CharField(max_length=255, null=True, blank=True)
    additional_info = models.JSONField(null=True, blank=True)
    # WhatsApp alarm messages per day from roomio's number; null means
    # settings.WA_DAILY_LIMIT, 0 turns WhatsApp off. Superadmin-only: a hotel
    # must not raise what roomio pays for.
    whatsapp_daily_limit = models.PositiveIntegerField(null=True, blank=True)

    objects: ClassVar[TenantQuerySet] = cast(TenantQuerySet, TenantQuerySet.as_manager())

    def __str__(self) -> str:
        return self.title

    class Meta:
        db_table = "main_tenant"
        ordering = ("id",)
        permissions: ClassVar = [
            ("view_alarmsettings", "Can view alarms"),
            ("change_alarmsettings", "Can change alarms"),
            ("view_generalsettings", "Can view general settings"),
            ("change_generalsettings", "Can change general settings"),
            ("view_integrationsettings", "Can view integration settings"),
            ("change_integrationsettings", "Can change integration settings"),
            ("view_notificationsettings", "Can view notification settings"),
            ("change_notificationsettings", "Can change notification settings"),
        ]


class TenantProfile(BaseModel):
    name = models.CharField(max_length=255, unique=True)
    profile_data = models.JSONField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    is_default = models.BooleanField(default=False)
    isolated_tb_core = models.BooleanField(default=False)
    isolated_tb_rule_engine = models.BooleanField(default=False)

    def __str__(self) -> str:
        return self.name

    class Meta:
        db_table = "main_tenant_profile"
        ordering = ("id",)
