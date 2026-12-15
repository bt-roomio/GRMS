from uuid import UUID

from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import Q, UniqueConstraint
from django.utils import timezone

from access_manager.querysets.card import CardQuerySet
from access_manager.querysets.card_log import CardLogQuerySet
from access_manager.querysets.group import GroupQuerySet, GroupRoomQuerySet
from access_manager.querysets.guest_card import GuestCardQuerySet
from access_manager.querysets.need_sync import NeedSyncDeviceQuerySet
from access_manager.querysets.staff import StaffQuerySet
from core.models import BaseModel, UpdateByModel


class TypeChoices(models.IntegerChoices):
    HOUSEKEEPING = 2, "HOUSEKEEPING"
    ENGINEERING = 3, "ENGINEERING"
    MASTER_CARD = 4, "MASTER_CARD"


class AccessGroupChoices(models.IntegerChoices):
    DENIED = 0, "DENIED"
    GUEST = 1, "GUEST"
    HOUSEKEEPING = 2, "HOUSEKEEPING"
    ENGINEERING = 3, "ENGINEERING"
    MASTER_CARD = 4, "MASTER_CARD"
    FAILED = 5, "FAILED"
    SUCCESS = 6, "SUCCESS"


ALL_DAYS = "all_days"
MONDAY = "monday"
TUESDAY = "tuesday"
WEDNESDAY = "wednesday"
THURSDAY = "thursday"
FRIDAY = "friday"
SATURDAY = "saturday"
SUNDAY = "sunday"

WEEK_DAYS = (
    (ALL_DAYS, "ALL_DAYS"),
    (MONDAY, "MONDAY"),
    (TUESDAY, "TUESDAY"),
    (WEDNESDAY, "WEDNESDAY"),
    (THURSDAY, "THURSDAY"),
    (FRIDAY, "FRIDAY"),
    (SATURDAY, "SATURDAY"),
    (SUNDAY, "SUNDAY"),
)


class Group(BaseModel, UpdateByModel):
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

    objects = GroupQuerySet.as_manager()

    def __str__(self):
        return str(self.id)

    class Meta(BaseModel.Meta, UpdateByModel.Meta):
        db_table = "access_manager_groups"
        constraints = [
            UniqueConstraint(
                fields=["name", "tenant"],
                condition=Q(is_active=True),
                name="unique_card_group",
            )
        ]


class Card(BaseModel, UpdateByModel):
    number = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", models.CASCADE)
    is_pwd = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    KNX = models.IntegerField(null=True, blank=True)
    additional_info = models.JSONField(null=True, blank=True)

    objects = CardQuerySet.as_manager()

    def __str__(self):
        return str(self.id)

    class Meta(BaseModel.Meta, UpdateByModel.Meta):
        db_table = "access_manager_cards"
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

    objects = CardLogQuerySet.as_manager()

    class Meta:
        managed = False
        db_table = "access_manager_card_logs"
        ordering = ["-event_ts"]

    def __str__(self):
        return f"{self.number} - {self.device} - {self.event_ts} - {self.access_group}"


class NeedSyncDevice(BaseModel, UpdateByModel):
    device = models.ForeignKey("main.Device", models.CASCADE)
    card = models.ForeignKey("access_manager.Card", models.CASCADE)
    need_sync = models.BooleanField(default=True)
    additional_info = models.JSONField(null=True, blank=True)

    objects = NeedSyncDeviceQuerySet.as_manager()

    @property
    def get_card_holder_name(self):
        staff_card = StaffCard.objects.select_related("staff").filter(card=self.card, is_active=True).first()
        if staff_card:
            return "staff", staff_card.staff.get_name()

        guest_card = GuestCard.objects.select_related("guest").filter(card=self.card, is_active=True).first()
        if guest_card:
            return "guest", guest_card.guest.get_name()

        return None, None

    class Meta(BaseModel.Meta, UpdateByModel.Meta):
        db_table = "access_manager_need_sync_devices"


class Staff(BaseModel):
    first_name = models.CharField(max_length=255)
    last_name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    group = models.ForeignKey("access_manager.Group", models.SET_NULL, null=True, blank=True)
    group_id: UUID
    additional_info = models.JSONField(null=True, blank=True)

    tenant = models.ForeignKey("main.Tenant", models.CASCADE)

    objects = StaffQuerySet.as_manager()

    def __str__(self):
        return str(self.id)

    def get_name(self):
        return str(self.first_name + " " + self.last_name)

    class Meta(BaseModel.Meta):
        db_table = "access_manager_staff"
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

    class Meta(BaseModel.Meta):
        db_table = "access_manager_staff_cards"
        constraints = [
            UniqueConstraint(
                fields=["card"],
                condition=Q(is_active=True),
                name="unique_active_staff_card",
            ),
        ]


def guest_sources():
    from main.models import Guest  # main.models imports this module

    return Guest.SOURCE.choices


class GuestCard(BaseModel, UpdateByModel):
    guest = models.ForeignKey("main.Guest", models.CASCADE)
    card = models.ForeignKey("access_manager.Card", models.CASCADE)
    is_active = models.BooleanField(default=True)
    is_blocked = models.BooleanField(default=False)
    # Channel of the last change (Guest.SOURCE); the acting user, if any, is in updated_by.
    updated_source = models.CharField(choices=guest_sources, max_length=50, null=True, blank=True)

    objects = GuestCardQuerySet.as_manager()

    class Meta(BaseModel.Meta, UpdateByModel.Meta):
        db_table = "access_manager_guest_cards"
        # One card may be active for several stays of the same multi-room reservation (one Guest per
        # room), so uniqueness is per guest; that it never crosses reservations is enforced in
        # activate_guest_card() and get_card_assignments().
        constraints = [
            UniqueConstraint(fields=["card", "guest"], condition=Q(is_active=True), name="unique_card_guest_active"),
        ]


class GroupRoom(BaseModel):
    group_id: UUID
    group = models.ForeignKey("access_manager.Group", models.CASCADE, "group_room")
    room = models.ForeignKey("main.Room", models.CASCADE, "group_room")
    additional_info = models.JSONField(null=True, blank=True)

    objects = GroupRoomQuerySet.as_manager()

    def __str__(self):
        return str(self.id)

    class Meta(BaseModel.Meta):
        db_table = "access_manager_group_rooms"


class GroupPublicSpace(BaseModel):
    group_id: UUID
    group = models.ForeignKey("access_manager.Group", models.CASCADE, "group_public_space")
    public_space = models.ForeignKey("main.PublicSpace", models.CASCADE, "group_public_space")
    additional_info = models.JSONField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "access_manager_group_public_spaces"

    def __str__(self):
        return f"{self.group} -> {self.public_space}"


class GuestPublicSpace(BaseModel):
    guest = models.ForeignKey("main.Guest", models.CASCADE)
    public_space = models.ForeignKey("main.PublicSpace", models.CASCADE)
    additional_info = models.JSONField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "access_manager_guest_public_spaces"

    def __str__(self):
        return f"{self.guest} -> {self.public_space}"


class CardDeviceSlot(BaseModel, UpdateByModel):
    card_number = models.CharField(max_length=100)
    device = models.ForeignKey("main.Device", models.CASCADE)
    slot = models.PositiveBigIntegerField(validators=[MaxValueValidator(65535)])
    additional_info = models.JSONField(null=True, blank=True)

    class Meta(BaseModel.Meta, UpdateByModel.Meta):
        unique_together = [("device", "card_number"), ("device", "slot")]
        db_table = "access_manager_card_device_slots"
