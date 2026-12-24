from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import CASCADE, SET_NULL, Case, Value, When

from core.models import BaseModel
from main.querysets.guest import GuestQuerySet


class Guest(BaseModel):
    class SOURCE(models.TextChoices):
        """Channel a check-in/check-out came through; the acting user (if any) is in *_by."""

        ROOMIO = "roomio", "Roomio"  # UI / REST API
        MEWS = "mews", "Mews"
        HOTEZA = "hoteza", "Hoteza"
        FIAS = "fias", "FIAS"
        AUTO = "auto", "Auto"  # scheduled tasks (auto_check_out)

    class STATUS(models.TextChoices):
        RESERVED = "reserved", "Reserved"
        CHECKED_IN = "checked_in", "Checked in"
        CHECKED_OUT = "checked_out", "Checked out"
        CANCELLED = "cancelled", "Cancelled"  # a reservation closed before anyone checked in

    name = models.CharField(max_length=255)
    # Set the two flags, `status` follows them. A reservation that is cancelled stays a reservation:
    # that is what tells it from a guest who has left.
    is_active = models.BooleanField(default=True)
    is_reservation = models.BooleanField(default=False)
    # Computed by the database, so bulk updates cannot leave it behind
    status = models.GeneratedField(
        expression=Case(
            When(is_active=True, is_reservation=True, then=Value("reserved")),
            When(is_active=True, then=Value("checked_in")),
            When(is_reservation=True, then=Value("cancelled")),
            default=Value("checked_out"),
        ),
        output_field=models.CharField(choices=STATUS.choices, max_length=20),
        db_persist=True,
    )
    reservation_number = models.CharField(max_length=255, null=True, blank=True)
    lastname = models.CharField(max_length=255, null=True, blank=True)
    gender = models.CharField(max_length=255, null=True, blank=True)
    nationality = models.CharField(max_length=255, null=True, blank=True)
    language = models.CharField(max_length=255, null=True, blank=True)
    title = models.CharField(max_length=255, null=True, blank=True)
    birthday = models.DateField(null=True, blank=True)
    check_in = models.DateTimeField(null=True, blank=True)
    check_out = models.DateTimeField(null=True, blank=True)
    auto_check_out = models.BooleanField(default=False)
    room = models.ForeignKey("main.Room", SET_NULL, "guests", null=True, blank=True)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    pms_id = models.CharField(max_length=255, null=True, blank=True)
    additional_info = models.JSONField(blank=True, null=True)
    check_in_by = models.ForeignKey("users.User", SET_NULL, "+", null=True, blank=True)
    check_in_source = models.CharField(choices=SOURCE.choices, max_length=50, null=True, blank=True)
    check_out_by = models.ForeignKey("users.User", SET_NULL, "+", null=True, blank=True)
    check_out_source = models.CharField(choices=SOURCE.choices, max_length=50, null=True, blank=True)

    objects: ClassVar[GuestQuerySet] = cast(GuestQuerySet, GuestQuerySet.as_manager())

    tenant_id: UUID
    room_id: UUID

    def __str__(self):
        return f"{self.name} {self.lastname} in {self.room}"

    def save(self, *args, **kwargs):
        # Django reads a generated column back on INSERT only: after an UPDATE it is loaded on access
        self.__dict__.pop("status", None)
        super().save(*args, **kwargs)

    def mark_checked_in(self, source: str, user=None) -> None:
        """Stamp a new stay; clears check-out marks left from a previous stay with the same record."""
        self.check_in_source = source
        self.check_in_by = user
        self.check_out_source = None
        self.check_out_by = None

    def mark_checked_out(self, source: str, user=None) -> None:
        self.check_out_source = source
        self.check_out_by = user

    def get_name(self) -> str:
        return f"{self.name} {self.lastname or ''}".strip()

    class Meta:
        db_table = "main_guest"
        ordering = ("created_at",)
        permissions: ClassVar = [
            ("change_guestmoveroom", "Can change guest move room"),
        ]
