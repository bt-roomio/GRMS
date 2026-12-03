from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import CASCADE, SET_NULL, Manager, Q, UniqueConstraint
from django.db.models.functions import Lower

from rest_framework.exceptions import ValidationError

from core.models import BaseModel, FullCleanOnSaveMixin
from main.querysets.device import DeviceQuerySet
from main.querysets.device_credentials import DeviceCredentialsQuerySet
from main.querysets.device_profile import DeviceProfileQuerySet
from shuttle.models import Relation


class Device(FullCleanOnSaveMixin, BaseModel):
    name = models.CharField(max_length=255)
    type = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    is_active = models.BooleanField(default=True)
    device_profile = models.ForeignKey("main.DeviceProfile", CASCADE, "devices")
    status = models.BooleanField(default=False)
    room = models.ForeignKey("main.Room", SET_NULL, "devices", null=True, blank=True)
    label = models.CharField(max_length=255, null=True, blank=True)
    additional_info = models.JSONField(null=True, blank=True)
    device_data = models.JSONField(null=True, blank=True)
    external_id = models.CharField(max_length=255, null=True, blank=True)
    card = models.ForeignKey("access_manager.Card", SET_NULL, null=True, blank=True)

    relations: Manager["Relation"]

    objects: ClassVar[DeviceQuerySet] = cast(DeviceQuerySet, DeviceQuerySet.as_manager())

    id: UUID
    tenant_id: UUID
    device_profile_id: UUID
    room_id: UUID | None

    def __str__(self):
        return str(self.name)

    def __repr__(self) -> str:
        return str(self.id)

    def clean(self):
        super().clean()
        if self.is_active:
            qs = Device.objects.filter(
                tenant=self.tenant,
                is_active=True,
                name__iexact=self.name,
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({"name": "A device with this name, tenant, and active status already exists."})

        if self.room and self.device_public_spaces.exists():  # ty: ignore
            raise ValidationError({"room": "Device cannot be connected to a room and a public space at the same time."})

    class Meta:
        db_table = "main_device"
        ordering = ("id",)
        constraints: ClassVar = [
            UniqueConstraint(
                Lower("name"), "tenant", condition=Q(is_active=True), name="unique_device_name_tenant_is_active"
            ),
        ]
        permissions: ClassVar = [
            ("add_devicefromconf", "Can add device from conf"),
        ]


class DeviceCredentials(BaseModel):
    credentials_id = models.CharField(unique=True, blank=True, null=True)
    credentials_type = models.CharField(max_length=255, blank=True, null=True)
    credentials_value = models.CharField(blank=True, null=True)
    device = models.OneToOneField("main.Device", CASCADE, blank=True, null=True, related_name="credentials")

    objects: ClassVar[DeviceCredentialsQuerySet] = cast(
        DeviceCredentialsQuerySet, DeviceCredentialsQuerySet.as_manager()
    )

    class Meta:
        db_table = "main_device_credentials"
        ordering = ("id",)


class DeviceProfile(FullCleanOnSaveMixin, BaseModel):
    name = models.CharField(max_length=255)
    type = models.CharField(max_length=255)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    active = models.BooleanField(default=True)
    state = models.BooleanField(default=True)
    image = models.TextField(blank=True, null=True)
    transport_type = models.CharField(max_length=255, blank=True, null=True)
    provision_type = models.CharField(max_length=255, blank=True, null=True)
    profile_data = models.JSONField(blank=True, null=True)
    description = models.CharField(blank=True, null=True)
    is_default = models.BooleanField(blank=True, null=True)
    default_queue_name = models.CharField(max_length=255, blank=True, null=True)
    provision_device_key = models.CharField(unique=True, blank=True, null=True)
    external_id = models.UUIDField(blank=True, null=True)

    objects: ClassVar[DeviceProfileQuerySet] = cast(DeviceProfileQuerySet, DeviceProfileQuerySet.as_manager())

    # TYPE
    tenant_id: UUID

    def clean(self):
        super().clean()
        if self.active:
            qs = DeviceProfile.objects.filter(
                tenant=self.tenant,
                active=True,
                name__iexact=self.name,
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError(
                    {"name": "A device profile with this name, tenant, and active status already exists."}
                )

    def __str__(self):
        return str(self.name)

    class Meta:
        db_table = "main_device_profile"
        ordering = ("id",)
        constraints: ClassVar = [
            UniqueConstraint(Lower("name"), "tenant", condition=Q(active=True), name="unique_active_device_profile")
        ]
