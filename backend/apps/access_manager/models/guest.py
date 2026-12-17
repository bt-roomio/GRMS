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
        choices=guest_sources,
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
        # One card may be active for several stays of the same multi-room reservation (one Guest per
        # room), so uniqueness is per guest; that it never crosses reservations is enforced in
        # activate_guest_card() and get_card_assignments().
        constraints = [
            UniqueConstraint(fields=["card", "guest"], condition=Q(is_active=True), name="unique_card_guest_active"),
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
