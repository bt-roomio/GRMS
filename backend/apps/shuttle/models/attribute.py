from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import CASCADE
from django.utils.timezone import now as timezone_now

from core.models import BaseModel, ValueFieldMixin
from shuttle.querysets.attributes import AttributeKvQuerySet


class AttributeKv(ValueFieldMixin, BaseModel):
    CLIENT_SCOPE = "CLIENT_SCOPE"
    SERVER_SCOPE = "SERVER_SCOPE"
    SHARED_SCOPE = "SHARED_SCOPE"
    ENTITY_TYPE = ((CLIENT_SCOPE, "CLIENT_SCOPE"), (SERVER_SCOPE, "SERVER_SCOPE"), (SHARED_SCOPE, "SHARED_SCOPE"))

    entity_type = models.CharField(max_length=255)
    entity = models.ForeignKey("main.Device", CASCADE, "attribute_kvs")
    attribute_type = models.CharField(max_length=255, choices=ENTITY_TYPE, default=SERVER_SCOPE)
    attribute_key = models.CharField(max_length=255)
    bool_v = models.BooleanField(blank=True, null=True)
    str_v = models.TextField(blank=True, null=True)
    long_v = models.BigIntegerField(blank=True, null=True)
    dbl_v = models.FloatField(blank=True, null=True)
    json_v = models.JSONField(blank=True, null=True)
    # Not auto_now: the MQ handlers write it explicitly in bulk_create/bulk_update.
    last_update_ts = models.DateTimeField(default=timezone_now)

    objects: ClassVar[AttributeKvQuerySet] = cast(AttributeKvQuerySet, AttributeKvQuerySet.as_manager())

    entity_id: UUID

    def save(self, *args, **kwargs):
        if not self._state.adding:
            self.last_update_ts = timezone_now()
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return str(self.id)

    class Meta:
        db_table = "shuttle_attribute_kv"
        ordering = ("id",)
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["entity_type", "attribute_type", "entity_id", "attribute_key"],
                name="unique_attrkv_type_scope_entity_key",
            ),
        ]
        indexes: ClassVar = [
            models.Index(
                fields=["entity_id", "attribute_type", "attribute_key"],
                name="ix_attrkv_entity_type_key",
            ),
        ]
        permissions: ClassVar = [
            ("view_attributelist", "Can view attribute lists"),
            ("add_attributelist", "Can add attribute lists"),
            ("add_attributerpc", "Can add attribute rpc"),
        ]
