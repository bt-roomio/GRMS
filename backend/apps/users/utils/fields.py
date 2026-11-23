from datetime import timedelta

from django.utils import timezone

RESET_PASSWORD_TTL = timedelta(hours=5)


def expires_hour():
    """Default expiry of a password reset token."""
    return timezone.now() + RESET_PASSWORD_TTL
