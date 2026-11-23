from typing import ClassVar, cast
from uuid import UUID

from django.db import models
from django.db.models import CASCADE, DO_NOTHING
from django.utils import timezone

from core.models import BaseModelTs, ValueFieldMixin
from shuttle.querysets.ts_kv import TsKvQuerySet
from shuttle.querysets.ts_kv_dictionary import TsKvDictionaryQuerySet
from shuttle.querysets.ts_kv_latest import TsKvLatestQuerySet


class TsKv(models.Model):
    """Telemetry history: a TimescaleDB hypertable on ``ts``, created by migrations (``managed = False``)."""

    ts = models.DateTimeField(default=timezone.now, primary_key=True)
    entity = models.ForeignKey("main.Device", CASCADE)
    key = models.ForeignKey("shuttle.TsKvDictionary", DO_NOTHING, to_field="key_id", db_column="key")
    bool_v = models.BooleanField(blank=True, null=True)
    str_v = models.TextField(blank=True, null=True)
    long_v = models.BigIntegerField(blank=True, null=True)
    dbl_v = models.FloatField(blank=True, null=True)
    json_v = models.JSONField(blank=True, null=True)

    objects: ClassVar[TsKvQuerySet] = cast(TsKvQuerySet, TsKvQuerySet.as_manager())

    entity_id: UUID

    def save(self, *args, **kwargs):
        if self.ts is None:
            self.ts = timezone.now()
        super().save(*args, **kwargs)

    class Meta:
        managed = False
        db_table = "shuttle_ts_kv"
        unique_together = ("ts", "key", "entity")
        ordering = ("-ts",)


class TsKvDictionary(models.Model):
    key = models.CharField(max_length=255, unique=True)
    key_id = models.AutoField(unique=True, primary_key=True)

    objects: ClassVar[TsKvDictionaryQuerySet] = cast(TsKvDictionaryQuerySet, TsKvDictionaryQuerySet.as_manager())

    def __str__(self) -> str:
        return self.key

    class Meta:
        db_table = "shuttle_ts_kv_dictionary"


class TsKvLatest(ValueFieldMixin, BaseModelTs):
    """The last telemetry value per (device, key); ``ts`` is the time of that value."""

    entity = models.ForeignKey("main.Device", CASCADE, "ts_kvs_latest")
    key = models.ForeignKey("shuttle.TsKvDictionary", DO_NOTHING, to_field="key_id", db_column="key")
    bool_v = models.BooleanField(blank=True, null=True)
    str_v = models.TextField(blank=True, null=True)
    long_v = models.BigIntegerField(blank=True, null=True)
    dbl_v = models.FloatField(blank=True, null=True)
    json_v = models.JSONField(blank=True, null=True)

    objects: ClassVar[TsKvLatestQuerySet] = cast(TsKvLatestQuerySet, TsKvLatestQuerySet.as_manager())

    entity_id: UUID

    class Meta:
        db_table = "shuttle_ts_kv_latest"
        ordering = ("id",)
        unique_together = ("entity", "key")
        indexes: ClassVar = [
            # The alarm evaluator selects by key across every device each tick.
            # ``unique_together`` leads with ``entity``, so it cannot serve that
            # and the scan would go sequential over the whole table.
            models.Index(fields=["key"], name="ix_ts_kv_latest_key"),
        ]
