"""Field mixins the base models are composed of.

They declare fields only; behaviour lives in :mod:`core.models.behaviors`.
Every timestamp is a ``DateTimeField``.
"""

import uuid

from django.db import models
from django.db.models import SET_NULL


class UUIDPrimaryKeyMixin(models.Model):
    """UUID primary key instead of an auto-increment."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class CreatedTrackingMixin(models.Model):
    """When and by whom the row was created.

    ``related_name="+"``: nothing reads the reverse side, and a reverse accessor
    per model would only clutter ``User``.
    """

    created_at = models.DateTimeField(auto_now_add=True, editable=False, null=True)
    created_by = models.ForeignKey("users.User", SET_NULL, "+", null=True, blank=True)

    class Meta:
        abstract = True


class UpdatedTrackingMixin(models.Model):
    """When and by whom the row was last changed."""

    updated_at = models.DateTimeField(auto_now=True, editable=False, null=True)
    updated_by = models.ForeignKey("users.User", SET_NULL, "+", null=True, blank=True)

    class Meta:
        abstract = True
