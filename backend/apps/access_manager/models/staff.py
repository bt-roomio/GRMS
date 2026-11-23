from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import Q, UniqueConstraint

from access_manager.querysets.staff import StaffQuerySet
from core.models import BaseModel


class Staff(BaseModel):
    first_name = models.CharField(max_length=255)
    last_name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    group = models.ForeignKey("access_manager.Group", models.SET_NULL, null=True, blank=True)
    group_id: UUID
    additional_info = models.JSONField(null=True, blank=True)

    tenant = models.ForeignKey("main.Tenant", models.CASCADE)

    objects: ClassVar[StaffQuerySet] = cast(StaffQuerySet, StaffQuerySet.as_manager())

    def __str__(self):
        return str(self.id)

    def get_name(self):
        return str(self.first_name + " " + self.last_name)

    class Meta:
        db_table = "access_manager_staff"
        ordering = ("id",)
        constraints = [
            UniqueConstraint(
                fields=["tenant", "first_name", "last_name"],
                condition=Q(is_active=True),
                name="unique_staff",
            )
        ]


class StaffCard(BaseModel):
    staff = models.ForeignKey("access_manager.Staff", models.CASCADE)
    card = models.ForeignKey("access_manager.Card", models.CASCADE)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.staff} -> {self.card}"

    class Meta:
        db_table = "access_manager_staff_cards"
        ordering = ("id",)
        constraints = [
            UniqueConstraint(
                fields=["card"],
                condition=Q(is_active=True),
                name="unique_active_staff_card",
            ),
        ]
