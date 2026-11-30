"""Model fields shared by every app."""

from django.db import models


class LowercaseEmailField(models.EmailField):
    """An email kept in lower case: when saved, updated and looked up.

    Unlike lowercasing in ``Model.save()``, this also covers ``bulk_create``,
    ``QuerySet.update()`` and lookups, so ``email=`` matches any spelling of the
    address and ``email__iexact`` is not needed.
    """

    def to_python(self, value):
        value = super().to_python(value)
        return value.lower() if isinstance(value, str) else value

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return value.lower() if isinstance(value, str) else value

    def pre_save(self, model_instance, add):
        # Write the lowered value back, so the saved instance matches its row.
        value = self.to_python(super().pre_save(model_instance, add))
        setattr(model_instance, self.attname, value)
        return value
