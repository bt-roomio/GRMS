import json

from channels_redis.serializers import BaseMessageSerializer

from core.utils.uuid_encode import json_default


class UUIDSafeJSONSerializer(BaseMessageSerializer):
    """
    JSON serializer for channels_redis: uuid.UUID -> str, datetime -> ISO 8601.
    Encryption/decryption stays in the base class (we don't override
    serialize/deserialize, only as_bytes/from_bytes).
    """

    def as_bytes(self, message):
        text = json.dumps(
            message,
            default=json_default,  # datetimes as ISO 8601, UUIDs and the rest as str
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return text.encode("utf-8")

    def from_bytes(self, message: bytes):
        return json.loads(message.decode("utf-8"))
