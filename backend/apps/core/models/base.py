"""Base models every app builds on.

* :class:`BaseModel` - UUID primary key plus creation audit.
* :class:`UpdateByModel` - update audit, mixed in next to :class:`BaseModel`
  where a model tracks changes: ``class Room(UpdateByModel, BaseModel)``.
* :class:`BaseModelTs` - UUID primary key plus the time of an event.
"""

from django.db import models
from django.utils import timezone

from core.models.mixins import CreatedTrackingMixin, UpdatedTrackingMixin, UUIDPrimaryKeyMixin


class BaseModel(UUIDPrimaryKeyMixin, CreatedTrackingMixin):
    class Meta:
        abstract = True


class UpdateByModel(UpdatedTrackingMixin):
    class Meta:
        abstract = True


class BaseModelTs(UUIDPrimaryKeyMixin):
    """``ts`` is when the event happened: set by the writer, not refreshed on every save."""

    ts = models.DateTimeField(default=timezone.now, null=True)

    class Meta:
        abstract = True
