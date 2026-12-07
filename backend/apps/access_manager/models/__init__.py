"""Models of the access_manager app, split by aggregate.

The re-exports keep imports such as
``from access_manager.models import Card, TypeChoices, WEEK_DAYS`` working.
"""

from access_manager.models.card import Card, CardDeviceSlot, CardLog
from access_manager.models.choices import (
    ALL_DAYS,
    FRIDAY,
    MONDAY,
    SATURDAY,
    SUNDAY,
    THURSDAY,
    TUESDAY,
    WEDNESDAY,
    WEEK_DAYS,
    AccessGroupChoices,
    TypeChoices,
)
from access_manager.models.group import Group, GroupPublicSpace, GroupRoom
from access_manager.models.guest import GuestCard, GuestPublicSpace, guest_sources
from access_manager.models.staff import Staff, StaffCard
from access_manager.models.sync import NeedSyncDevice

__all__ = [
    # choices / constants
    "AccessGroupChoices",
    "TypeChoices",
    "WEEK_DAYS",
    "ALL_DAYS",
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
    # models
    "Card",
    "CardDeviceSlot",
    "CardLog",
    "Group",
    "GroupPublicSpace",
    "GroupRoom",
    "GuestCard",
    "GuestPublicSpace",
    "NeedSyncDevice",
    "Staff",
    "StaffCard",
    "guest_sources",
]
