from typing import ClassVar, cast

from django.core.validators import MaxValueValidator
from django.db import models
from django.utils import timezone

from access_manager.models.choices import AccessGroupChoices
from access_manager.querysets.card import CardQuerySet
from access_manager.querysets.card_log import CardLogQuerySet
from core.models import BaseModel, UpdateByModel


class Card(UpdateByModel, BaseModel):
    number = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", models.CASCADE)
    is_pwd = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    KNX = models.IntegerField(null=True, blank=True)
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[CardQuerySet] = cast(CardQuerySet, CardQuerySet.as_manager())

    def __str__(self):
        return str(self.id)

    class Meta:
        db_table = "access_manager_cards"
        ordering = ("id",)
        unique_together = ("number", "tenant")


class CardLog(models.Model):
    created_at = models.DateTimeField(primary_key=True, default=timezone.now)
    tenant = models.ForeignKey("main.Tenant", models.CASCADE)
    number = models.CharField(max_length=200)
    event_ts = models.DateTimeField()
    access_group = models.IntegerField(
        choices=AccessGroupChoices.choices,
        help_text="Must be one of: HOUSEKEEPING, ENGINEERING, MASTER_CARD",
    )

    device = models.ForeignKey("main.Device", models.DO_NOTHING)
    staff = models.ForeignKey(
        "access_manager.Staff",
        models.DO_NOTHING,
        null=True,
        blank=True,
        related_name="card_logs",
    )
    guest = models.ForeignKey("main.Guest", models.DO_NOTHING, null=True, blank=True, related_name="card_logs")

    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[CardLogQuerySet] = cast(CardLogQuerySet, CardLogQuerySet.as_manager())

    class Meta:
        managed = False
        db_table = "access_manager_card_logs"
        ordering = ["-event_ts"]

    def __str__(self):
        return f"{self.number} - {self.device} - {self.event_ts} - {self.access_group}"


class CardDeviceSlot(UpdateByModel, BaseModel):
    card_number = models.CharField(max_length=100)
    device = models.ForeignKey("main.Device", models.CASCADE)
    slot = models.PositiveBigIntegerField(validators=[MaxValueValidator(65535)])
    additional_info = models.JSONField(null=True, blank=True)

    def __str__(self):
        return f"{self.card_number} @ {self.device} (slot {self.slot})"

    class Meta:
        db_table = "access_manager_card_device_slots"
        ordering = ("id",)
        unique_together = [("device", "card_number"), ("device", "slot")]
