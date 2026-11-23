from typing import ClassVar, cast
from uuid import UUID

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import CASCADE, SET_NULL, Q, UniqueConstraint

from rest_framework.exceptions import ValidationError

from core.models import BaseModel, FullCleanOnSaveMixin, UpdateByModel
from main.querysets.guest import GuestQuerySet
from main.querysets.room import RoomQuerySet
from main.querysets.room_history import RoomHistoryQuerySet
from main.querysets.room_type import RoomTypeQuerySet
from main.utils.default_state import default_state


class Room(FullCleanOnSaveMixin, UpdateByModel, BaseModel):
    """
    If change Room model, don't forget about RoomHistory model.
    """

    Available = 0
    CheckedIn = 1
    Occupied = 2
    DoNotDisturb = 3
    MakeUpRoom = 4
    Reserved = 5

    AVAILABLE = "Available"
    CHECKEDIN = "CheckedIn"
    OCCUPIED = "Occupied"
    DONOTDISTURB = "DoNotDisturb"
    MAKEUPROOM = "MakeUpRoom"
    RESERVED = "Reserved"

    STATE = (
        (Available, AVAILABLE),
        (CheckedIn, CHECKEDIN),
        (Occupied, OCCUPIED),
        (DoNotDisturb, DONOTDISTURB),
        (MakeUpRoom, MAKEUPROOM),
        (Reserved, RESERVED),
    )

    ON = "ON"
    OFF = "OFF"
    STATUS = ((ON, "on"), (OFF, "off"))

    number = models.CharField(max_length=100)
    label = models.CharField(max_length=255, null=True, blank=True)
    floor = models.CharField(max_length=255)
    block = models.CharField(max_length=255)
    active = models.BooleanField(default=True)
    state = ArrayField(models.PositiveSmallIntegerField(choices=STATE), default=default_state)
    public_area_id = models.IntegerField(null=True, blank=True)
    pan_id = models.CharField(max_length=255, null=True, blank=True)
    building = models.CharField(max_length=255, null=True, blank=True)
    door_lock_device = models.OneToOneField(
        "main.Device", SET_NULL, null=True, blank=True, related_name="as_door_lock_room"
    )
    type = models.ForeignKey("main.RoomType", CASCADE, null=True, blank=True)
    suite = models.ForeignKey("self", CASCADE, null=True, blank=True)
    tenant = models.ForeignKey("main.Tenant", CASCADE, "rooms")
    status = models.CharField(max_length=255, choices=STATUS, default=OFF)
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[RoomQuerySet] = cast(RoomQuerySet, RoomQuerySet.as_manager())

    tenant_id: UUID
    guests: GuestQuerySet

    def __str__(self):
        return self.number

    def clean(self):
        super().clean()
        if self.state is not None and self.Available in self.state and self.CheckedIn in self.state:
            raise ValidationError({"state": "The state field cannot contain both Available and CheckedIn."})

    def save(self, *args, **kwargs):
        # full_clean() runs in FullCleanOnSaveMixin.save() before the row is written.
        super().save(*args, **kwargs)
        self._sync_room_history()

    _HISTORY_TRACKED_FIELDS = ("number", "floor", "block", "active", "state", "status")

    def _history_snapshot(self) -> dict:
        """Field values for the next RoomHistory row."""
        return {
            "number": self.number,
            "floor": self.floor,
            "block": self.block,
            "active": self.active,
            "state": self.state,
            "status": self.status,
            "tenant": self.tenant,
            "public_area_id": self.public_area_id,
            "pan_id": self.pan_id,
            "building": self.building,
            "door_lock_device": self.door_lock_device,
            "room_type": self.type,
            "suite": self.suite,
            "updated_by": self.updated_by,
            "room_id": str(self.pk),
        }

    def _sync_room_history(self):
        """Add a history row on the first save or when a tracked field has changed."""
        last = RoomHistory.objects.filter(room_id=self.pk).order_by("created_at").last()
        if last is not None and not any(
            getattr(last, field) != getattr(self, field) for field in self._HISTORY_TRACKED_FIELDS
        ):
            return
        RoomHistory.objects.create(**self._history_snapshot())

    class Meta:
        db_table = "main_room"
        ordering = ("id",)
        constraints: ClassVar = [
            UniqueConstraint(
                fields=["number", "floor", "block", "tenant"], condition=Q(active=True), name="unique_active_room"
            )
        ]
        permissions: ClassVar = [
            ("add_roomfromconf", "Can add room from conf"),
            ("view_roomstatus", "Can view room status"),
        ]


class RoomHistory(UpdateByModel, BaseModel):
    number = models.CharField(max_length=100)
    floor = models.CharField(max_length=255)
    block = models.CharField(max_length=255)
    active = models.BooleanField(default=True)
    state = ArrayField(models.PositiveSmallIntegerField(choices=Room.STATE), default=list)
    public_area_id = models.IntegerField(null=True, blank=True)
    pan_id = models.CharField(max_length=255, null=True, blank=True)
    building = models.CharField(max_length=255, null=True, blank=True)
    door_lock_device = models.ForeignKey(
        "main.Device", SET_NULL, null=True, blank=True, related_name="as_door_lock_device_history"
    )
    room_type = models.ForeignKey("main.RoomType", CASCADE, null=True, blank=True)
    suite = models.ForeignKey("main.Room", CASCADE, "+", null=True, blank=True)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    status = models.CharField(max_length=255, choices=Room.STATUS, default=Room.OFF)
    room = models.ForeignKey("main.Room", CASCADE)
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[RoomHistoryQuerySet] = cast(RoomHistoryQuerySet, RoomHistoryQuerySet.as_manager())

    def __str__(self):
        return str(self.number)

    class Meta:
        db_table = "main_room_history"
        ordering = ("id",)
        default_related_name = "room_history"


class RoomType(BaseModel):
    title = models.CharField(max_length=255)
    active = models.BooleanField(default=True)
    check_in_out_address = models.IntegerField(null=True, blank=True)
    check_in_value = models.IntegerField(null=True, blank=True)
    check_out_value = models.IntegerField(null=True, blank=True)
    reserver_value = models.IntegerField(null=True, blank=True)
    app_server_sip_server_enable = models.BooleanField(null=True, blank=True)
    app_server_sip_account_num = models.IntegerField(null=True, blank=True)
    vip_status_address = models.IntegerField(null=True, blank=True)
    vip_status_on_value = models.IntegerField(null=True, blank=True)
    vip_status_off_value = models.IntegerField(null=True, blank=True)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    dashboard = models.ForeignKey("main.Dashboard", CASCADE, "room_types", null=True, blank=True)
    engineering_dashboard = models.ForeignKey(
        "main.Dashboard", CASCADE, "engineering_room_types", null=True, blank=True
    )

    objects: ClassVar[RoomTypeQuerySet] = cast(RoomTypeQuerySet, RoomTypeQuerySet.as_manager())

    tenant_id: UUID

    def __str__(self):
        return str(self.title)

    class Meta:
        db_table = "main_room_type"
        ordering = ("id",)
        unique_together = (("title", "tenant"),)
