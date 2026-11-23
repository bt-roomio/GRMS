from django.db import models


class TypeChoices(models.IntegerChoices):
    HOUSEKEEPING = 2, "HOUSEKEEPING"
    ENGINEERING = 3, "ENGINEERING"
    MASTER_CARD = 4, "MASTER_CARD"


class AccessGroupChoices(models.IntegerChoices):
    DENIED = 0, "DENIED"
    GUEST = 1, "GUEST"
    HOUSEKEEPING = 2, "HOUSEKEEPING"
    ENGINEERING = 3, "ENGINEERING"
    MASTER_CARD = 4, "MASTER_CARD"
    FAILED = 5, "FAILED"
    SUCCESS = 6, "SUCCESS"


ALL_DAYS = "all_days"
MONDAY = "monday"
TUESDAY = "tuesday"
WEDNESDAY = "wednesday"
THURSDAY = "thursday"
FRIDAY = "friday"
SATURDAY = "saturday"
SUNDAY = "sunday"

WEEK_DAYS = (
    (ALL_DAYS, "ALL_DAYS"),
    (MONDAY, "MONDAY"),
    (TUESDAY, "TUESDAY"),
    (WEDNESDAY, "WEDNESDAY"),
    (THURSDAY, "THURSDAY"),
    (FRIDAY, "FRIDAY"),
    (SATURDAY, "SATURDAY"),
    (SUNDAY, "SUNDAY"),
)
