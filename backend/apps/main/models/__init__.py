"""Models of the main app, split by aggregate.

The re-exports keep ``from main.models import Room`` and the like working,
and Django discovers the models through this package.
"""

from main.models.dashboard import Dashboard, WidgetType
from main.models.device import Device, DeviceCredentials, DeviceProfile
from main.models.guest import Guest
from main.models.public_space import DevicePublicSpaces, PublicSpace, RoomTypePublicSpaces
from main.models.room import Room, RoomHistory, RoomType
from main.models.settings import AdminSettings, GlobalSettingsTemplate
from main.models.tenant import Tenant, TenantGroup, TenantProfile

__all__ = [
    "AdminSettings",
    "Dashboard",
    "Device",
    "DeviceCredentials",
    "DeviceProfile",
    "DevicePublicSpaces",
    "GlobalSettingsTemplate",
    "Guest",
    "PublicSpace",
    "Room",
    "RoomHistory",
    "RoomType",
    "RoomTypePublicSpaces",
    "Tenant",
    "TenantGroup",
    "TenantProfile",
    "WidgetType",
]
