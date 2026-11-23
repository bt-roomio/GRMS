from typing import ClassVar, cast

from django.db import models
from django.db.models import CASCADE, UniqueConstraint
from django.db.models.functions import Lower
from django.utils import timezone

from core.models import BaseModel, UpdateByModel
from main.querysets.global_settings_template import GlobalSettingsTemplateQuerySet


class AdminSettings(UpdateByModel, BaseModel):
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    key = models.CharField(max_length=255)
    json_value = models.JSONField(null=True, blank=True)

    def __str__(self) -> str:
        return self.key

    class Meta:
        db_table = "main_admin_settings"
        ordering = ("id",)


class GlobalSettingsTemplate(UpdateByModel, BaseModel):
    """A reusable preset of settings, owned by a tenant."""

    # Status of a template applied to a room, see GlobalSettingsRoomSerializer.
    UP_TO_DATE = "up_to_date"  # applied after the last config change
    OUTDATED = "outdated"  # the config changed after it was applied
    DELETED = "deleted"  # the applied template no longer exists
    STATUSES = (UP_TO_DATE, OUTDATED, DELETED)

    tenant = models.ForeignKey("main.Tenant", CASCADE, "global_settings_templates")
    name = models.CharField(max_length=255)
    config = models.JSONField(default=dict, blank=True)
    # Unlike updated_at it ignores renames: rooms applied before this moment are outdated.
    config_updated_at = models.DateTimeField(default=timezone.now)
    used = models.PositiveIntegerField(default=0)

    objects: ClassVar[GlobalSettingsTemplateQuerySet] = cast(
        GlobalSettingsTemplateQuerySet, GlobalSettingsTemplateQuerySet.as_manager()
    )

    def __str__(self) -> str:
        return self.name

    class Meta:
        db_table = "main_global_settings_template"
        ordering = ("-created_at",)
        constraints: ClassVar = [
            UniqueConstraint("tenant", Lower("name"), name="unique_global_settings_template_tenant_name")
        ]
