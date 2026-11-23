from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import CASCADE

from rest_framework.exceptions import ValidationError

from core.models import BaseModel
from main.models.device import Device
from main.querysets.public_space import DevicePublicSpacesQuerySet, PublicSpaceQuerySet, RoomTypePublicSpacesQuerySet


class PublicSpace(BaseModel):
    floor = models.CharField(max_length=255)
    block = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    accessible_for_guest = models.BooleanField(default=False)
    tenant = models.ForeignKey("main.Tenant", models.CASCADE)
    dashboard = models.ForeignKey("main.Dashboard", models.SET_NULL, null=True, blank=True)
    additional_info = models.JSONField(null=True, blank=True)

    objects: ClassVar[PublicSpaceQuerySet] = cast(PublicSpaceQuerySet, PublicSpaceQuerySet.as_manager())

    tenant_id: UUID

    def __str__(self):
        return str(self.name)

    @property
    def devices(self):
        return Device.objects.filter(device_public_spaces__public_space=self)

    class Meta:
        db_table = "main_public_spaces"
        ordering = ("id",)
        unique_together = ("name", "tenant")


class DevicePublicSpaces(BaseModel):
    device = models.ForeignKey("main.Device", CASCADE)
    public_space = models.ForeignKey("main.PublicSpace", CASCADE)

    objects: ClassVar[DevicePublicSpacesQuerySet] = cast(
        DevicePublicSpacesQuerySet, DevicePublicSpacesQuerySet.as_manager()
    )

    def clean(self):
        super().clean()
        if self.device.tenant != self.public_space.tenant:
            raise ValidationError({"tenant": "Device's tenant and Public Space's tenant must be the same."})
        if self.device.room:
            raise ValidationError(
                {"device": "Device is already connected to a room and cannot be linked to a public space."}
            )

    class Meta:
        db_table = "main_device_public_spaces"
        ordering = ("id",)
        unique_together = ("device", "public_space")
        default_related_name = "device_public_spaces"


class RoomTypePublicSpaces(BaseModel):
    room_type = models.ForeignKey("main.RoomType", CASCADE)
    public_space = models.ForeignKey("main.PublicSpace", CASCADE)

    objects: ClassVar[RoomTypePublicSpacesQuerySet] = cast(
        RoomTypePublicSpacesQuerySet, RoomTypePublicSpacesQuerySet.as_manager()
    )

    class Meta:
        db_table = "main_room_type_public_spaces"
        ordering = ("id",)
        unique_together = ("room_type", "public_space")
        default_related_name = "room_type_public_spaces"
