import os

from config.settings.components import env_list

RABBIT_HOST = os.getenv("RABBIT_HOST", "rabbitmq")
RABBIT_PORT = os.getenv("RABBIT_PORT", "5672")
RABBIT_LOGIN = os.getenv("RABBIT_LOGIN", "guest")
RABBIT_PASSWORD = os.getenv("RABBIT_PASSWORD", "guest")

# Device activity debounce: a message from an online device whose lastActivityTime was written less than
# this many seconds ago does not touch the DB, cache or WebSocket. Keep it well below the 60 s inactivity
# threshold of active_attribute_server_scope: the stored lastActivityTime may lag by up to this window.
DEVICE_ACTIVITY_DEBOUNCE_SEC = int(os.getenv("DEVICE_ACTIVITY_DEBOUNCE_SEC", "10"))

WEBRTC_BROKER_URL = os.getenv("WEBRTC_BROKER_URL")

WS_INTERVAL = os.getenv("WS_INTERVAL", "5")

HOTEZA_WHITELIST = env_list("HOTEZA_WHITELIST")

CLIENT_TOKENS = os.getenv("CLIENT_TOKENS", "").split(" ")
