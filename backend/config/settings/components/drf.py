from datetime import timedelta

# Rest Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ("rest_framework_simplejwt.authentication.JWTAuthentication",),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "core.utils.pagination.PageSizePagination",
    "PAGE_SIZE": 15,
    "DEFAULT_SCHEMA_CLASS": "core.schema.AutoSchema",
    "DEFAULT_THROTTLE_RATES": {
        "auth_token": "20/min",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=30),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Roomio GRMS API",
    "VERSION": "v1",
    "DESCRIPTION": "WebSocket API (`/api/ws/v2/`): [AsyncAPI](/api/v1/asyncapi/)",
    "SERVE_INCLUDE_SCHEMA": False,
    # Tags come from the first path segment after /api/v1 (main, shuttle, alarms, ...).
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    # Separate components for read and write shapes, so read-only fields are not asked for in requests.
    "COMPONENT_SPLIT_REQUEST": True,
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True},
    # Swagger UI / ReDoc assets from drf-spectacular-sidecar via collectstatic, not from a CDN.
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    # One name per choice set where field names alone would clash or repeat.
    "ENUM_NAME_OVERRIDES": {
        "AttributeScopeEnum": "shuttle.models.AttributeKv.ENTITY_TYPE",
        "AlarmSeverityEnum": "alarms.constants.AlarmSeverity",
        "CheckSourceEnum": "main.models.Guest.SOURCE",
        "FleetJobStatusEnum": "fleet.models.FleetJob.STATUS",
        "MappingProfileScopeEnum": "services.models.MappingProfile.Scope",
        "RoomStatusEnum": "main.models.Room.STATUS",
        "TagTypeEnum": ["attribute", "telemetry"],
        "TsSortEnum": ["ts", "-ts"],
        "CreatedAtSortEnum": ["created_at", "-created_at"],
    },
}
