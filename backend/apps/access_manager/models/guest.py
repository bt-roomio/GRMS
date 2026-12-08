from typing import ClassVar, cast

from django.db import models
from django.db.models import Q, UniqueConstraint

from access_manager.querysets.guest_card import GuestCardQuerySet
from core.models import BaseModel, UpdateByModel


def guest_sources():
    from main.models import Guest  # main.models imports this module

    return Guest.SOURCE.choices


class GuestCard(UpdateByModel, BaseModel):
    guest = models.ForeignKey("main.Guest", models.CASCADE)
    card = models.ForeignKey("access_manager.Card", models.CASCADE)
    is_active = models.BooleanField(default=True)
    is_blocked = models.BooleanField(default=False)
    # Channel of the last change (Guest.SOURCE); the acting user, if any, is in updated_by.
    updated_source = models.CharField(
        choices=guest_sources,  # ty: ignore[invalid-argument-type]  # callable choices, Django 5.0+
        max_length=50,
        null=True,
        blank=True,
    )

    objects: ClassVar[GuestCardQuerySet] = cast(GuestCardQuerySet, GuestCardQuerySet.as_manager())

    def __str__(self):
        return f"{self.guest} -> {self.card}"

    class Meta:
        db_table = "access_manager_guest_cards"
        ordering = ("id",)
        constraints = [
            UniqueConstraint(fields=["card"], condition=Q(is_active=True), name="unique_card_active"),
        ]


class GuestPublicSpace(BaseModel):
    guest = models.ForeignKey("main.Guest", models.CASCADE)
    public_space = models.ForeignKey("main.PublicSpace", models.CASCADE)
    additional_info = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = "access_manager_guest_public_spaces"
        ordering = ("id",)

    def __str__(self):
        return f"{self.guest} -> {self.public_space}"
