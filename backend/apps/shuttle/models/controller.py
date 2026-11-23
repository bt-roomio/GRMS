from typing import ClassVar, cast

from django.db import models
from django.db.models import CASCADE

from core.models import BaseModel, UpdateByModel
from core.utils.files import controller_file
from shuttle.querysets.controller import ControllerQuerySet


class ControllerFile(UpdateByModel, BaseModel):
    content = models.FileField(upload_to=controller_file)
    tenant = models.ForeignKey("main.Tenant", CASCADE)
    file_type = models.CharField(max_length=255, default="firmware")

    class Meta:
        db_table = "shuttle_controller_file"


class Controller(UpdateByModel, BaseModel):
    name = models.CharField(max_length=255, blank=True, null=True)
    mac_address = models.CharField(max_length=255)
    file = models.ForeignKey("shuttle.ControllerFile", CASCADE)
    tenant = models.ForeignKey("main.Tenant", CASCADE)

    objects: ClassVar[ControllerQuerySet] = cast(ControllerQuerySet, ControllerQuerySet.as_manager())

    class Meta:
        db_table = "shuttle_controller"
