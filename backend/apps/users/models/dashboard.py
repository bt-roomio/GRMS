from typing import ClassVar

from django.db import models
from django.db.models import UniqueConstraint
from django.utils.translation import gettext_lazy as _

from core.models import BaseModel


class DashboardPosition(BaseModel):
    """Where a dashboard sits in a user's own ordering; dashboards without a row go last."""

    user = models.ForeignKey(
        "users.User",
        models.CASCADE,
        related_name="dashboard_positions",
        help_text=_("User this ordering belongs to"),
    )
    dashboard = models.ForeignKey(
        "main.Dashboard",
        models.CASCADE,
        related_name="positions",
        help_text=_("Dashboard being positioned"),
    )
    position = models.PositiveIntegerField(help_text=_("Zero-based place in the user's list"))

    class Meta:
        db_table = "users_dashboard_positions"
        ordering = ("position",)
        constraints: ClassVar = [
            UniqueConstraint(fields=["user", "dashboard"], name="unique_dashboard_position_user"),
        ]
