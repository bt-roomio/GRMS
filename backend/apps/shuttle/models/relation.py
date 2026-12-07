from typing import ClassVar, cast

from django.db import models
from django.db.models import CASCADE

from core.models import BaseModel, UpdateByModel
from shuttle.querysets.relation import RelationQuerySet


class Relation(UpdateByModel, BaseModel):
    from_id = models.ForeignKey("main.Device", CASCADE, "from_relations")
    from_type = models.CharField(max_length=255)
    to_id = models.ForeignKey("main.Device", CASCADE, "to_relations")
    to_type = models.CharField(max_length=255)
    relation_type_group = models.CharField(max_length=255)
    relation_type = models.CharField(max_length=255)
    additional_info = models.JSONField(blank=True, null=True)

    objects: ClassVar[RelationQuerySet] = cast(RelationQuerySet, RelationQuerySet.as_manager())

    class Meta:
        db_table = "shuttle_relation"
        ordering = ("id",)
        unique_together = (("from_id", "from_type", "relation_type_group", "relation_type", "to_id", "to_type"),)
