from typing import ClassVar, cast

from django.db import models

from access_manager.models.guest import GuestCard
from access_manager.models.staff import StaffCard
from access_manager.querysets.need_sync import NeedSyncDeviceQuerySet
from core.models import BaseModel, UpdateByModel


class NeedSyncDevice(UpdateByModel, BaseModel):
    device = models.ForeignKey("main.Device", models.CASCADE)
    card = models.ForeignKey("access_manager.Card", models.CASCADE)
    need_sync = models.BooleanField(default=True)
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[NeedSyncDeviceQuerySet] = cast(NeedSyncDeviceQuerySet, NeedSyncDeviceQuerySet.as_manager())

    @property
    def get_card_holder_name(self):
        staff_card = StaffCard.objects.select_related("staff").filter(card=self.card, is_active=True).first()
        if staff_card:
            return "staff", staff_card.staff.get_name()

        guest_card = GuestCard.objects.select_related("guest").filter(card=self.card, is_active=True).first()
        if guest_card:
            return "guest", guest_card.guest.get_name()

        return None, None

    class Meta:
        db_table = "access_manager_need_sync_devices"
        ordering = ("id",)
