from django.utils import timezone

from shuttle.models import AttributeKv
from shuttle.services.state_history import STATE_HISTORY_KEYS, record_state_history


def save_attributes(devices, available_fields, scope):
    attributes = {}

    for key, item in available_fields.items():
        fields = {"bool_v": None, "str_v": None, "long_v": None, "dbl_v": None, "json_v": None}
        field, value = item[0], item[1]
        fields[field] = value
        has_history = scope == AttributeKv.SERVER_SCOPE and key in STATE_HISTORY_KEYS

        for device in devices:
            lookup = {"entity_id": device, "attribute_type": scope, "attribute_key": key}
            previous = AttributeKv.objects.filter(**lookup).first() if has_history else None
            now = timezone.now()
            attribute, _ = AttributeKv.objects.update_or_create(
                **lookup, defaults={"entity_type": "DEVICE", **fields, "last_update_ts": now}
            )
            if has_history and (previous is None or previous.bool_v != attribute.bool_v):
                record_state_history([attribute], attribute.last_update_ts)
            attributes[str(device)] = attributes.get(str(device), {})
            attributes[str(device)][key] = value

    return attributes
