# Global Settings: global settings templates

Reference on global settings templates: the data model, how a template is applied to devices,
how the template status of a room is computed, REST API, permissions, limitations and tests.

How to build the frontend screens is described in [`global-settings-frontend.md`](global-settings-frontend.md).

## Contents

1. [Overview](#1-overview)
2. [Code map](#2-code-map)
3. [Data model](#3-data-model)
4. [Applying a template](#4-applying-a-template)
5. [The template of a room and its status](#5-the-template-of-a-room-and-its-status)
6. [REST API](#6-rest-api)
7. [Permissions](#7-permissions)
8. [Limitations and known quirks](#8-limitations-and-known-quirks)
9. [Tests](#9-tests)

---

## 1. Overview

**A global settings template (`GlobalSettingsTemplate`)** is a named set of settings
(`config`, an arbitrary JSON object) that can be sent to the devices of selected rooms at once.
A template belongs to a tenant: other tenants do not see it, and the name is unique within the tenant,
case-insensitively.

**Applying** writes the settings to device attributes and sends them to the devices:

- each `config` key → a **SHARED_SCOPE** attribute of the device;
- the template id → the **SERVER_SCOPE** attribute `template_id` (it later shows which template is set);
- shared attributes go to the devices through RabbitMQ, the device's reply is not awaited.

There is no separate "which template is in which room" table: the source of truth is the `template_id` attribute
on the device.

```mermaid
flowchart LR
    UI[Frontend] -->|POST apply-preset| API[ApplyGlobalSettingsTemplateView]
    API --> SVC[apply_template]
    SVC -->|bulk upsert| ATTR[(AttributeKv<br/>SHARED: config<br/>SERVER: template_id)]
    SVC -->|on_commit| WS[publish_updates_attribute_batch_task<br/>WS stream attributes]
    SVC -->|on_commit| PUSH[push_shared_attributes_task]
    PUSH -->|RabbitMQ fromGRMS| DEV[Gateways / sub-devices]
    ATTR -->|template_id| ROOMS[GET global-settings/rooms/<br/>template + status]
```

---

## 2. Code map

| File | What is inside |
| --- | --- |
| `main/models.py` | `GlobalSettingsTemplate`, status constants `UP_TO_DATE` / `OUTDATED` / `DELETED` |
| `main/querysets/global_settings_template.py` | `list()`: search and sorting of the template list |
| `main/querysets/room.py` | `RoomQuerySet.global_settings()`: rows of the rooms page in one SQL query |
| `main/serializers/global_settings_template.py` | Serializers of the template, filter parameters, room row, body of the apply request |
| `main/services/global_settings.py` | `apply_template()` and `push_shared_attributes()` |
| `main/tasks.py` | `push_shared_attributes_task` (queue `default`) |
| `main/views/global_settings_template.py` | All API views |
| `shuttle/utils/attributes_message.py` | `build_attributes_message()`: the RabbitMQ message format (shared with `shuttle/views/attributes.py`) |

---

## 3. Data model

Table `main_global_settings_template`, base class `services.models.BaseModel`
(UUID, `created_at`/`updated_at` as `DateTimeField`, `created_by`/`updated_by`).

| Field | Type | Description |
| --- | --- | --- |
| `tenant` | FK → `Tenant` | Owner. Deleting the tenant deletes its templates |
| `name` | `CharField(255)` | Unique within the tenant, case-insensitively (`UniqueConstraint("tenant", Lower("name"))`). Trimmed |
| `config` | `JSONField`, default `{}` | The settings. Only a JSON object |
| `config_updated_at` | `DateTimeField` | The moment of the last **`config` change**. Renaming does not touch it. Needed for the `outdated` status |
| `used` | `PositiveIntegerField` | How many times the template was applied (one application = +1, however many rooms there are) |

`config_updated_at` changes in `GlobalSettingsTemplateSerializer.update()` only if the new
`config` differs from the stored one. Comparing with `updated_at` would be wrong: renaming a template
would then make all rooms "outdated".

---

## 4. Applying a template

`apply_template(template, room_ids)` in `main/services/global_settings.py`.

### 4.1. Which devices

All **active** devices (`is_active=True`) of the selected rooms: gateways, locks, sensors,
sub-devices. Not only the device shown on the rooms page.

If the rooms have no active device at all, nothing is written, `used` does not grow, the response is
`{"devices": []}`.

### 4.2. Writing the attributes

One transaction:

1. `config` keys are sorted by type with `find_compatible_field`:

   | Value in JSON | `AttributeKv` column |
   | --- | --- |
   | `true` / `false` | `bool_v` |
   | string | `str_v` |
   | integer | `long_v` |
   | decimal | `dbl_v` |
   | object / array | `json_v` |
   | `null` | **skipped**, the attribute is not written |

2. One `bulk_create(update_conflicts=True)` for all devices: SHARED_SCOPE keys of `config` and
   SERVER_SCOPE `template_id` (a string with the template UUID). Applying again overwrites the value and
   its type, the other columns are cleared. `last_update_ts` is the moment of application in ms.
   Rows are sorted in the same order as the upserts of `mq-async` to avoid deadlocks.
3. `used = used + 1`.

After the commit:

- `publish_updates_attribute_batch_task` sends the changes to the WS group
  `attribute_kv_updates_<tenant_id>` (the `attributes` stream and other subscribers of this group);
- `push_shared_attributes_task` sends the shared attributes to the devices (if `config` is not empty).

### 4.3. Sending to the devices

`push_shared_attributes(device_ids, attributes)` opens **one** RabbitMQ connection for the whole
list and writes to the `fromGRMS` queue. The message format (`build_attributes_message`):

A gateway (`additional_info.gateway == true`) gets the attributes directly:

```json
{
  "targetDeviceUUID": "<gateway id>",
  "topic": "v1/devices/me/attributes",
  "data": {"temperature": 22, "eco_mode": true}
}
```

A sub-device gets them through its gateway:

```json
{
  "targetDeviceUUID": "<gateway id>",
  "topic": "v1/gateway/attributes",
  "data": {"device": "Thermostat-102", "data": {"temperature": 22, "eco_mode": true}}
}
```

The gateway of a sub-device is the `from_id` of an incoming `Relation` from a device with
`additional_info.gateway == true`; if there are several, the earliest one is used. A sub-device
without a gateway is skipped with the `WARNING` "Device %s has no parent gateway, shared attributes not pushed".
The log shows the total: "Global settings template attributes pushed to N of M devices".

On `AMQPError` the task is retried up to 3 times with a 30 s pause. A retry sends the whole list again,
so some devices may get the same values twice. The values are identical, so
the device simply overwrites them.

---

## 5. The template of a room and its status

The rooms page (`GET global-settings/rooms/`) shows only rooms with at least one
active device, and one device for each of them:
**the first active one**: `additional_info.primary == true` first, then the oldest. The template
is read from SERVER_SCOPE `template_id` **of that same device**. Templates of other devices in the room
are not visible on the page.

The room list is built with one SQL query (subqueries for the device and the `template_id` attribute), then a second
query fetches the tenant's templates by the ids found.

| `template` / `status` | When |
| --- | --- |
| `null` | The shown device has no `template_id` |
| `up_to_date` | `last_update_ts` of the `template_id` attribute ≥ `config_updated_at` of the template |
| `outdated` | `config` of the template was changed after it was applied. Apply it again |
| `deleted` | The tenant has no template with this id: deleted, another tenant's, or garbage in the attribute. `name` = `null` |

`up_to_date` means "applied after the last change of the template", **not** "confirmed by the
device". There is no confirmation from the device, sending is fire-and-forget.

---

## 6. REST API

The base path is `/api/v1/main/`. The Swagger tag is `main`. Validation errors are `400`
in the usual DRF format: `{"<field>": ["<message>"]}`.

### 6.1. Template list

`GET global-settings/templates/`

| Parameter | Value |
| --- | --- |
| `search_field` | Only `name` |
| `search_value` | Substring, case-insensitive |
| `sort_by` | `created_at`, `-created_at` (default), `name`, `-name`, `used`, `-used`. Can be repeated |
| `page` | From `1`, default `1` |
| `size` | `1`–`200`, default `50` |

```json
{
  "count": 1,
  "results": [
    {
      "id": "9b0c7e2a-5d41-4f6e-8a3b-1c2d3e4f5a6b",
      "name": "Default hotel",
      "config": {"timezone": 5, "guest_auto_block": true},
      "used": 3,
      "config_updated_at": "2026-11-16T10:00:00Z",
      "created_at": "2026-11-16T10:00:00Z",
      "updated_at": "2026-11-16T10:00:00Z"
    }
  ]
}
```

### 6.2. Creation

`POST global-settings/templates/` → `201` with the template object.

```json
{"name": "Default hotel", "config": {"timezone": 5}}
```

- `name` is required; `config` is optional (default `{}`).
- `used`, `config_updated_at` are read-only, values sent for them are ignored.

Errors:

| Message | Reason |
| --- | --- |
| `Global settings template with name '<name>' already exists.` | The name is taken in this tenant (case-insensitively) |
| `Config must be a JSON object.` | `config` is an array, a string or a number |

### 6.3. Reading, changing, deleting

| Method | Path | Response |
| --- | --- | --- |
| `GET` | `global-settings/templates/<id>/` | `200` with the object; `404` if the tenant has no such template |
| `PUT` | `global-settings/templates/<id>/` | `200` with the object |
| `DELETE` | `global-settings/templates/<id>/` | `204` |

`PUT`: `name` is **required**, `config` may be left out, then it does not change. If `config`
is sent and differs from the current one, `config_updated_at` is updated and all rooms with this template
become `outdated`.

`DELETE` does not touch the devices: the attributes and `template_id` stay, the rooms show `deleted`.

### 6.4. Rooms

`GET global-settings/rooms/` returns the active rooms of the tenant that have at least one active
device, **without pagination**, sorted by `block`, `floor`, `number`. Rooms without devices
(or with inactive ones only) are not returned: there is nothing to apply a template to.

| Parameter | Value |
| --- | --- |
| `room_types` | Comma-separated room type ids; the parameter can be repeated |
| `blocks` | A block/floor selection rule, the parameter is repeated for each rule (see below) |
| `search_field` | `number`, `floor`, `block`, `room_type`, `device` |
| `search_value` | Substring, case-insensitive. Sent only together with `search_field` |

Format of a `blocks` rule:

| Rule | What it selects |
| --- | --- |
| `1:1,2,3` | Block `1`, floors `1`, `2`, `3` |
| `2` | The whole block `2` |
| `:1,2` | Floors `1` and `2` in all blocks |

Rules are combined with OR: `blocks=:1&blocks=2` is the first floor everywhere and the whole block 2. If
a block occurs twice and one of its rules has no floors, the whole block wins. `room_types`,
`blocks` and the search are combined with AND.

`search_field=device` searches by the name of the **shown** device, not of all devices in the room.
`floor` and `block` in the search are substrings: `floor` + `1` finds floors `1`, `10`, `11`. An exact choice
of floors is made with `blocks`.

```json
[
  {
    "id": "5e1f2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b",
    "number": "101",
    "floor": "1",
    "block": "A",
    "room_type": {"id": "7a8b9c0d-1e2f-4a3b-8c4d-5e6f7a8b9c0d", "title": "Standard"},
    "device": {"id": "2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e", "name": "RCU-101"},
    "template": {"id": "9b0c7e2a-5d41-4f6e-8a3b-1c2d3e4f5a6b", "name": "Default hotel", "status": "up_to_date"}
  }
]
```

`room_type` and `template` can be `null`, `device` is always there.

Errors:

| Message | Reason |
| --- | --- |
| `Invalid blocks rule '<raw>', expected <block>, <block>:<floor>,<floor> or :<floor>,<floor>.` | A rule with neither a block nor floors (`:`) |
| `search_value is required with search_field.` | Only `search_field` was sent |
| `search_field is required with search_value.` | Only `search_value` was sent |
| `Must be a valid UUID.` (in `room_types`) | Invalid type id |

### 6.5. Applying

`POST global-settings/apply-preset/`

```json
{
  "room_ids": ["5e1f2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b"],
  "template_id": "9b0c7e2a-5d41-4f6e-8a3b-1c2d3e4f5a6b"
}
```

The `200` response has the ids of the devices the template was written to:

```json
{"devices": ["2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e"]}
```

Duplicates in `room_ids` are removed. Errors:

| Message | Reason |
| --- | --- |
| `This list may not be empty.` | Empty `room_ids` |
| `Rooms not found: <id>, <id>.` | The room does not exist, is inactive or belongs to another tenant. Nothing is applied |
| `Global settings template not found.` | The tenant has no such template |

---

## 7. Permissions

| Endpoint | Permissions |
| --- | --- |
| `GET templates/`, `GET templates/<id>/` | `main.view_globalsettingstemplate` |
| `POST templates/` | `main.add_globalsettingstemplate` |
| `PUT templates/<id>/` | `main.change_globalsettingstemplate` |
| `DELETE templates/<id>/` | `main.delete_globalsettingstemplate` |
| `GET rooms/` | `main.view_room` + `main.view_globalsettingstemplate` |
| `POST apply-preset/` | `main.view_globalsettingstemplate` + `shuttle.add_attributerpc` |

In the fixture `users/fixtures/roles_permissions.yaml` the `TENANT_ADMIN` role has all permissions. Without them:
`403`. All requests are limited to the user's tenant: templates of others give `404` (CRUD) or `400`
(applying).

---

## 8. Limitations and known quirks

- **Keys of the previous template are not removed.** Apply A `{x, y}`, then B `{x}`: the device
  keeps `y` from A, although `template_id` = B.
- **A key removed from `config` stays on the devices**, even after applying again.
- **`null` in `config` is ignored**: it cannot reset a value.
- **The template is written to all active devices of the room**, while the page shows only one.
- **No confirmation from the device**: `up_to_date` is the state on the server.
- **A race on name uniqueness**: two simultaneous requests with the same name can both pass validation,
  the second one gets `500` from `UniqueConstraint`.
- **There is no search by template name on the rooms page**: the name is fetched after the selection.

---

## 9. Tests

| File | What it checks |
| --- | --- |
| `main/tests/test_global_settings_template.py` | CRUD, name uniqueness, optional `config`, `config_updated_at`, permissions, tenant isolation |
| `main/tests/test_global_settings_room.py` | `room_types`/`blocks` filters, search, choice of the shown device, template statuses |
| `main/tests/test_global_settings_apply.py` | Writing attributes, applying again, `used`, rooms and templates of others, RabbitMQ message format, a sub-device without a gateway |

```bash
./manage.py test apps/main/tests/test_global_settings_template.py \
  apps/main/tests/test_global_settings_room.py apps/main/tests/test_global_settings_apply.py
```
