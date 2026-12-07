"""Behaviour mixins: shared model logic, no fields."""

from django.db import models


class FullCleanOnSaveMixin(models.Model):
    """Runs ``full_clean()`` on every ``save()``.

    List it first among the bases so the validation runs before any other ``save``.
    """

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    class Meta:
        abstract = True


class ValueFieldMixin(models.Model):
    """``get_value`` for the key-value models that keep a value in one of several typed columns."""

    VALUE_FIELDS = ("bool_v", "str_v", "dbl_v", "long_v", "json_v")

    @property
    def get_value(self):
        """The first non-empty column of :attr:`VALUE_FIELDS`, or ``None``."""
        return next(
            (value for field in self.VALUE_FIELDS if (value := getattr(self, field)) is not None),
            None,
        )

    class Meta:
        abstract = True
