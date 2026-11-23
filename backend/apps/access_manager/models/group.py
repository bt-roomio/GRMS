from typing import ClassVar, cast
from uuid import UUID

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q, UniqueConstraint

from access_manager.models.choices import WEEK_DAYS, TypeChoices
from access_manager.querysets.group import GroupQuerySet, GroupRoomQuerySet
from core.models import BaseModel, UpdateByModel


class Group(UpdateByModel, BaseModel):
    name = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", on_delete=models.CASCADE, related_name="card_groups")
    week_days = ArrayField(models.CharField(max_length=10, choices=WEEK_DAYS))
    start_time = models.TimeField()
    end_time = models.TimeField()
    expiry_date = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    additional_info = models.JSONField(null=True, blank=True)
    group_type = models.IntegerField(
        choices=TypeChoices.choices,
        help_text="Must be one of: HOUSEKEEPING, ENGINEERING, MASTER_CARD",
    )

    objects: ClassVar[GroupQuerySet] = cast(GroupQuerySet, GroupQuerySet.as_manager())

    def __str__(self):
        return str(self.id)

    class Meta:
        db_table = "access_manager_groups"
        ordering = ("id",)
        constraints = [
            UniqueConstraint(
                fields=["name", "tenant"],
                condition=Q(is_active=True),
                name="unique_card_group",
            )
        ]


class GroupRoom(BaseModel):
    group_id: UUID
    group = models.ForeignKey("access_manager.Group", models.CASCADE, "group_room")
    room = models.ForeignKey("main.Room", models.CASCADE, "group_room")
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[GroupRoomQuerySet] = cast(GroupRoomQuerySet, GroupRoomQuerySet.as_manager())

    def __str__(self):
        return str(self.id)

    class Meta:
        db_table = "access_manager_group_rooms"
        ordering = ("id",)


class GroupPublicSpace(BaseModel):
    group_id: UUID
    group = models.ForeignKey("access_manager.Group", models.CASCADE, "group_public_space")
    public_space = models.ForeignKey("main.PublicSpace", models.CASCADE, "group_public_space")
    additional_info = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = "access_manager_group_public_spaces"
        ordering = ("id",)

    def __str__(self):
        return f"{self.group} -> {self.public_space}"
