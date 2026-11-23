from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import CASCADE, UniqueConstraint
from django.db.models.functions import Lower

from rest_framework.exceptions import ValidationError

from core.models import BaseModel, FullCleanOnSaveMixin
from main.querysets.dashboard import DashboardQuerySet
from main.querysets.widget_type import WidgetTypeQuerySet


class Dashboard(FullCleanOnSaveMixin, BaseModel):
    MAIN_DASHBOARD = "main_dashboard"
    PUBLIC_SPACE_DASHBOARD = "public_space_dashboard"

    title = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    configuration = models.JSONField(blank=True, null=True)
    assigned_customers = models.CharField(max_length=255, blank=True, null=True)
    mobile_hide = models.BooleanField(default=False)
    mobile_order = models.IntegerField(blank=True, null=True)
    image = models.ImageField(upload_to="dashboard", null=True, blank=True)
    external_id = models.UUIDField(blank=True, null=True)

    objects: ClassVar[DashboardQuerySet] = cast(DashboardQuerySet, DashboardQuerySet.as_manager())

    tenant_id: UUID

    def clean(self):
        super().clean()
        qs = Dashboard.objects.filter(
            tenant=self.tenant,
            title__iexact=self.title,
        )
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        if qs.exists():
            raise ValidationError({"name": "A dashboard with this title and tenant already exists."})

    def __str__(self):
        return str(self.title)

    class Meta:
        db_table = "main_dashboard"
        ordering = ("id",)
        constraints: ClassVar = [UniqueConstraint(Lower("title"), "tenant", name="unique_dashboard_title_tenant")]
        permissions: ClassVar = [
            ("view_dashboardtype", "Can view dashboard types"),
        ]


class WidgetType(BaseModel):
    name = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    deprecated = models.BooleanField(default=False)
    fqn = models.CharField(max_length=512, blank=True, null=True)
    descriptor = models.JSONField(blank=True, null=True)
    image = models.CharField(max_length=1000000, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    tags = models.TextField(blank=True, null=True)
    external_id = models.UUIDField(blank=True, null=True)

    objects: ClassVar[WidgetTypeQuerySet] = cast(WidgetTypeQuerySet, WidgetTypeQuerySet.as_manager())

    def __str__(self):
        return str(self.name)

    class Meta:
        db_table = "main_widget_type"
        ordering = ("created_at",)
        unique_together = ("name", "tenant")
