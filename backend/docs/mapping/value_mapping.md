# Hoteza ↔ GRMS: Value Mapping, implementation and API

Oct 28, 2026 · <https://room.io>

## Overview

GRMS now gives Hoteza tag values in the Hoteza format and accepts values from it in the same format. The conversion is defined by the hotel's mapping profiles, not by code. Stages 1–3 are done.

| Stage             | What is done                                                                                              | Status   |
| ----------------- | --------------------------------------------------------------------------------------------------------- | -------- |
| 1. Engine         | Pure functions for value conversion and rule validation: `services/mapping/`                              | Done     |
| 2. Models and API | Profiles, rules, migrations, REST API                                                                     | Done     |
| 3. Integration    | Tags API (`GET`/`PUT`) and WebSocket (`room_tags`, `tag`) return and accept values in the integrator's format | Done |
| Review            | 9 code review findings fixed: shared `TagType`, `RESTRICT`, integer range bounds and others               | Done     |
| Rules by tag      | A rule is bound to tag names (`tag_names`), not to a `TagType`; overrides and the test run were removed   | Done     |
| Profile scopes    | `room_type` and `device` profiles next to the integration's one: a rule is looked up device → room_type → tenant | Done |
| Several targets   | A `room_type`/`device` profile covers several room types or devices (`room_types`, `devices`)             | Done     |
| Composite Mapping | One integrator value from several tags, writing back with a chain of RPCs, virtual tags                   | Done     |
| Test Mapping API  | `POST mapping-test/`: a run of any rule without saving and without RPC                                    | Done     |
| 4. Hoteza profile | A ready Hoteza profile as a fixture or management command                                                 | Not started |

If an integration has no profile, everything works as before: values go out and come in in the GRMS format.

## How it works

Each tag value goes through the rule whose `tag_names` contains the tag name (an attribute or telemetry key), from the integration's profile or its profiles for the room type and device.

- **Profile (`MappingProfile`)**: a set of rules of one integrator (for example `hoteza`) within a hotel. `name` is unique within the hotel.
- **Rule (`MappingRule`)**: how the value of tags named in `tag_names` is converted to the integrator's format and back, on any device. One rule can cover several tags (`["dimmer", "dimmer_2"]`), but a tag name belongs to at most one rule of a profile. Two tags of the same type on one device can have different rules or a shared one.
- **Attachment**: the `mapping_profile` field of the integration. Only a profile with the `tenant` scope and the same integrator as the integration can be attached. A new `tenant` profile attaches itself to the active integration of its integrator if that has no profile yet; an attached one can only be replaced with an explicit `PUT integration/<id>/`.
- **Scope (`scope`)**: `tenant` (default), `room_type` or `device`. A `room_type`/`device` profile names its targets, one or several room types (`room_types`) or devices (`devices`), and applies to its integrator's integration in the hotel; it does not need to be attached. A target belongs to at most one profile of the integrator in the hotel (guaranteed by the database). Such a profile only needs the rules that differ from the integration's profile. Specific profiles work only while the integration has a `mapping_profile`: `null` turns the mapping off entirely.

The rule of a tag is looked up along a chain: the profile of the tag's device → the profile of the type of its room → the profile of the integration; the first rule containing the tag name is used. A tag without a rule in the whole chain goes unchanged, so to exclude a tag everywhere, remove its rule from the integration's profile. A tag cannot be excluded for one device or room type only: a specific profile can replace a rule but not cancel it. The rule is found by the tag name, the `TAG_TYPES` attribute is not needed for that. `tag_type` and `tag_ranges` still come from `TAG_TYPES`: without an entry the value is converted anyway, and `tag_ranges` stays `null`.

**Reading** (`GET /tags/<room_id>/`, `GET /tag/<id>/`, WebSocket `room_tags` and `tag`): `value` and `tag_ranges` are converted to the integrator's format, `tag_name` and `tag_type` stay as in GRMS. A value the rule cannot convert goes out as `null`.

**Writing** (`PUT /tag/<id>/`): the integrator's value is converted to a GRMS value and checked against the device's `tag_ranges` before the RPC is sent. Then, as before: first the RPC to the device, saved only on success.

Rules are read on every request and on every WebSocket push, so edits apply at once, without reconnecting.

```mermaid
flowchart LR
    H[Hoteza] -- "PUT value (Hoteza format)" --> API[Tags API / WebSocket]
    API -- "GET / push (Hoteza format)" --> H
    API <--> M[TagMapper]
    M -- "to_grms → RPC" --> D[Device]
    D -- "GRMS value → to_external" --> M
    R["Rule by tag name:<br/>device → room_type → tenant"] -.-> M
```

Both reading and writing go through one `TagMapper`; the rules of the integration's profile and of its integrator's specific profiles are read fresh on every request.

## Rule format

A rule is a JSON object in the profile's `rules` array. In rules, "GRMS" is the value in our system and "external" is the value for the integrator.

| Field                 | Required      | Values                                                                                                                                               |
| --------------------- | ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tag_names`           | yes           | Non-empty list of attribute or telemetry keys, up to 255 characters each. A tag name belongs to at most one rule of the profile                     |
| `external.value_type` | yes           | `integer`, `number`, `string`, `boolean`: the type of the integrator's value                                                                         |
| `transform`           | yes           | The conversion method, see below                                                                                                                     |
| `direction`           | no, `both`    | `both`: both ways; `to_external`: read only (PUT gives 400); `to_grms`: write only (reading returns the GRMS value)                                  |
| `on_invalid`          | no, `reject`  | What to do with an invalid value on write: `reject`: 400; `skip`: skip it; `clamp`: pull it to the nearest allowed one (numbers only); `const`: write `on_invalid_value` |
| `on_invalid_value`    | with `const`  | The GRMS value sent to the device instead of an invalid one. Required with `on_invalid: const`, must be absent with any other `on_invalid`          |

**`transform` types:**

| `type`        | Fields                                                                          | When to use                                                                                                       |
| ------------- | ------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `enum`        | `map`: a list of `{"grms": …, "external": …}`                                   | Fixed values: fan speed, mode, on/off                                                                             |
| `range`       | `grms`: `{min, max, step?}`, `external`: `{min, max, step?}`, `invert?`         | A linear scale: dimmer 0–255 ↔ 0–100                                                                              |
| `linear`      | `ops`: a list of `{"op": "multiply"\|"divide"\|"add"\|"subtract", "value": number}` | Units: tenths of a degree → degrees. The reverse conversion is built automatically                            |
| `passthrough` | —                                                                               | The value is the same, only its type has to be converted                                                          |

`range` and `linear` require a numeric `value_type`. For `integer` the result is rounded half up, and range bounds in `tag_ranges` are rounded inwards (`"0-49.8"` → `"0-49"`). Numbers stored as a string (`"22"`) are accepted as numbers; in `enum` types are compared strictly (`"1"` ≠ `1`, but `1.0` = `1`).

An example of a profile with two rules:

```json
{
  "name": "Hoteza",
  "integrator": "hoteza",
  "rules": [
    {
      "tag_names": ["fanSpeed"],
      "external": { "value_type": "integer" },
      "transform": {
        "type": "enum",
        "map": [
          { "grms": "Low", "external": 1 },
          { "grms": "Medium", "external": 2 },
          { "grms": "High", "external": 3 }
        ]
      }
    },
    {
      "tag_names": ["dimmer", "dimmer_2"],
      "external": { "value_type": "integer" },
      "transform": {
        "type": "range",
        "grms": { "min": 0, "max": 255 },
        "external": { "min": 0, "max": 100, "step": 10 }
      },
      "on_invalid": "clamp"
    }
  ]
}
```

## API for the frontend

All endpoints are under `/api/v1/services/`, require a JWT (`Authorization: Bearer …`) and work only with data of the user's hotel. Another hotel's object answers 404. In Swagger they are in the **services** section.

| Method and path                          | What it does                                          | Permission                           |
| ---------------------------------------- | ----------------------------------------------------- | ------------------------------------ |
| `GET mapping-profiles/`                  | List of profiles with rules                           | `view_mappingprofile`                |
| `POST mapping-profiles/`                 | Create a profile with rules                           | `add_mappingprofile`                 |
| `GET mapping-profiles/<id>/`             | One profile                                           | `view_mappingprofile`                |
| `PUT mapping-profiles/<id>/`             | Replace the profile and **all** its rules             | `change_mappingprofile`              |
| `DELETE mapping-profiles/<id>/`          | Delete; `mapping_profile` of integrations becomes `null` | `delete_mappingprofile`           |
| `POST mapping-test/`                     | Run a rule without saving and without RPC             | `view_mappingprofile`                |
| `PUT integration/<id>/`                  | New field `mapping_profile` (profile id or `null`)    | `change_integration`                 |

The permissions have the `services.` prefix; without them: 403. Hotel admins get them from `./manage.py give_perms`.

### List

The response is `{"count": N, "results": […]}`. Parameters: `page` (from 1), `size` (default 50, maximum 500), `search` (substring in `name`), `integrator` (integrator name), `sort_by`: `name`, `-name`, `created_at`, `-created_at` (default `name`), `scope` (`tenant`, `room_type`, `device`), `room_type` and `device` (target id: the profile it belongs to).

### Profile

The `POST`/`PUT` body is as in the example in the "Rule format" section. The response adds `id`, `integrations` (ids of the integrations using the profile), `created_at`, `updated_at`, and every rule has the default values filled in (`direction: "both"`, `on_invalid: "reject"`).

Checked on save:

- `name` is unique within the hotel; `integrator` exists.
- A tag name is not repeated within a rule or across the rules of the profile: the rule of a tag is found by name, a rule has no `id` of its own.
- The structure of each rule is valid. `grms` values are not checked against ranges on save: different devices have different ones. On write the result is checked against `tag_ranges` of the tag from `TAG_TYPES`.
- `scope` and the targets agree: `tenant` has empty `room_types` and `devices`; `room_type` has non-empty `room_types`, `device` has `devices`. An error is a 400 in the field that does not fit. Repeated ids in a list are collapsed.
- No target belongs to another profile of this integrator in the hotel: 400 in `room_types` or `devices`, one line per taken target, `"Device <id> already belongs to the integrator's profile '<name>'."`. If a parallel save took the target between the check and the write, that is also a 400 in this field, not a 500.
- On `PUT`: the profile is not used by integrations of another integrator, and a profile attached to an integration stays `tenant`. A `scope` missing from the body is kept; a sent list of targets replaces the stored one entirely, and without a list the targets stay as they were if the scope does not change. When the scope changes, the targets of the previous scope are removed.
- A deleted room type or device disappears from the profile. A profile without targets affects nothing; the next `PUT` will require targets.
- `DELETE` of a `tenant` profile does not touch the specific profiles: they start working again as soon as any profile of this integrator is attached to the integration.

An example of a device profile where the temperature is returned in °C without conversion and the other tags come from `hoteza`:

```json
{
  "name": "Hoteza, room 101",
  "integrator": "hoteza",
  "scope": "device",
  "devices": ["30c2dbba-db57-4cbf-b722-6312f46e3b48"],
  "rules": [
    {
      "tag_names": ["Room Temperature"],
      "external": { "value_type": "number" },
      "transform": { "type": "passthrough" }
    }
  ]
}
```

Errors are the standard DRF 400. Errors of a single rule come at its index in the array:

```json
{
  "rules": [
    {
      "non_field_errors": [
        "transform.external.step must be a positive number."
      ]
    },
    {}
  ]
}
```

Errors of the profile as a whole come as a list of strings: `{"rules": ["Duplicate tag names: ['fanSpeed']."]}`.

### Integration

`PUT integration/<id>/` accepts `mapping_profile`. If the field is not sent, the profile stays. A profile of another integrator or one with the `room_type`/`device` scope gives a 400 in `mapping_profile`.

Tag types are no longer connected with the mapping: `PUT`/`DELETE tag-types/<id>/` work as they did before it.

## What changes for Hoteza

The addresses and the response shape do not change, only the `value` and `tag_ranges` values do. The integration is identified by the `ClientToken` and `AccessToken` headers (for WebSocket, or `client_token`/`access_token` in the query string).

An example of the `fanSpeed` tag in `GET /api/v1/services/tags/<room_id>/` with the rule from the example above:

| Field        | Without a profile           | With a profile |
| ------------ | --------------------------- | ------------ |
| `tag_type`   | `"FCUSPEED"`                | `"FCUSPEED"` |
| `value`      | `"Medium"`                  | `2`          |
| `tag_ranges` | `["Low", "Medium", "High"]` | `[1, 2, 3]`  |

`PUT /api/v1/services/tag/<id>/` with the body `{"value": 3}` sends `"High"` to the device. Possible responses:

| Case                                | Response                                                                                              |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------- |
| The device accepted it              | 200 `{"tag": {…}, "rpc": {…}}`, the tag in the Hoteza format                                          |
| The device refused or did not answer | 502, as before                                                                                       |
| The value did not pass the rule     | 400 `{"value": ["…"], "code": "type" \| "direction" \| "unmapped" \| "invalid"}`, no RPC is sent      |
| A rule with `on_invalid: skip`      | 200 `{"tag": {…}, "rpc": null, "skipped": true}`, the tag is not changed                              |
| A rule with `on_invalid: clamp`     | The value is pulled to an allowed one and written                                                     |
| A rule with `on_invalid: const`     | The rule's `on_invalid_value` goes to the device; the response is as for a successful write           |
| A composite tag                     | A chain of writes, see "Reverse conversion"; 409 `busy` if a chain of this tag is already running     |

The 400 body is `{"value": ["…"], "code": "…", "field": "value"}` (for a composite tag `field` is a path like `set.mode`, `inputs.mode`). `code` values: `type`: wrong value type; `direction`: the rule does not work this way; `unmapped`: no pair in the enum; `invalid`: outside the `range` scale or `tag_ranges` with `reject`.

Hoteza has to recognise a skipped write by the `skipped` flag: the response code is the same, 200. A tag value that cannot be converted on read comes as `null`.

## Composite Mapping

A composite rule builds one integrator value from several GRMS tags, and on write breaks one integrator value down into an ordered list of tag writes. A Hoteza example: `AC ON OFF` + `AC Mode` → `fcumode`.

| `AC ON OFF` | `AC Mode` | `fcumode` |
| ----------- | --------- | --------- |
| 0           | any       | 0         |
| 1           | Heat      | 1         |
| 1           | Cool      | 2         |

The rules are stored in the profile's `composite_rules` field (a JSON array). The `rules` array and its format do not change. Old profiles get `composite_rules: []`. If the field is not sent in `PUT`, the stored composite rules stay.

### Format

```json
{
  "id": "fcumode",
  "output": { "tag_name": "fcumode", "value_type": "integer", "tag_type": "FCUMODE", "tag_ranges": [0, 1, 2] },
  "inputs": [
    { "alias": "power", "tag_name": "AC ON OFF", "source": "telemetry" },
    { "alias": "mode", "tag_name": "AC Mode", "source": "telemetry" }
  ],
  "direction": "both",
  "conditions": [
    { "when": { "power": 0 }, "value": 0 },
    { "when": { "power": 1, "mode": "Heat" }, "value": 1 },
    { "when": { "power": 1, "mode": "Cool" }, "value": 2 }
  ],
  "actions": [
    { "value": 0, "set": [{ "alias": "power", "value": 0 }] },
    { "value": 1, "set": [{ "alias": "mode", "value": "Heat" }, { "alias": "power", "value": 1 }] },
    { "value": 2, "set": [{ "alias": "mode", "value": "Cool" }, { "alias": "power", "value": 1, "required": true }] }
  ],
  "on_no_match": "reject",
  "on_missing": "skip"
}
```

| Field                | Required                | Values                                                                                                                                                                   |
| -------------------- | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`                 | yes                     | 1–64 characters: letters, digits, `_ . -`. Unique within the profile, specific profiles override the rule by it                                                         |
| `output.tag_name`    | yes                     | Name of the output tag. Unique among the profile's composite rules, not in `tag_names` of regular rules and not equal to any input                                      |
| `output.value_type`  | yes                     | `integer`, `number`, `string`, `boolean`                                                                                                                                 |
| `output.tag_type`    | no                      | `tag_type` of the virtual tag                                                                                                                                            |
| `output.tag_ranges`  | no                      | Allowed output values (in the integrator's format). If set, all `value`s are checked against them. If not, all values of the conditions and actions are used            |
| `inputs`             | yes                     | Non-empty list: `alias` (an identifier, unique), `tag_name`, `source` (`attribute`: a CLIENT_SCOPE attribute, `telemetry`: the latest telemetry)                       |
| `direction`          | no, `both`              | `both`, `to_external` (read only), `to_grms` (write only)                                                                                                                |
| `conditions`         | for reading             | A list of `{when, value}`: `when` is alias → constraint, `value` is the integrator's value                                                                               |
| `actions`            | for writing             | A list of `{value, set}`: `set` is an ordered list of writes `{alias, value, required?}`. The `value`s of actions are unique. `required` is `true` by default            |
| `on_no_match`        | no, `reject`            | No matching condition or action: `reject`: an error, `skip`: skip, `const`: return `default_value` (reading only)                                                       |
| `default_value`      | with `const`            | The integrator's value for reading when no condition matched                                                                                                             |
| `on_missing`         | no, `skip`              | The result depends on an input without a value: `skip`: `null`, `reject`: an error                                                                                       |

**Constraints in `when`:** a literal (equality, types are strict as in `enum`: `"1"` ≠ `1`, but `1.0` = `1`), `{"in": [...]}` or `{"min": a, "max": b}` (inclusive, either bound may be missing, numbers as strings are accepted). An alias missing from `when` means "any value".

**Checks on save** (400, errors by rule index and field path):

- `id`, `alias` and `output.tag_name` are unique; the output does not overlap with the profile's regular rules or with the inputs;
- every alias in `when` and `set` is declared in `inputs`; one tag (`source` + `tag_name`) is not read by two inputs;
- the `value`s of conditions and actions and `default_value` match `value_type` and `output.tag_ranges`;
- **no conflicting conditions**: two conditions with different `value`s cannot both match any set of values (for example, `{"power": 0}` and `{"mode": "Cool"}` overlap at `power=0, mode=Cool`). Conditions with the same `value` may overlap;
- **reverse actions agree with the conditions**: if the writes of an action fully determine a condition, it must give the same value (writing `2` and reading `1` is not allowed).

```json
{
  "composite_rules": [
    {},
    {
      "conditions[3]": ["Overlaps conditions[0] with another value: an input set would match both."],
      "actions[0].set[0].alias": ["alias must name an input."]
    }
  ]
}
```

Errors of the list as a whole come as strings: `{"composite_rules": ["Composite rule ids ['fcumode'] repeat."]}`.

### Forward conversion (GRMS → integrator)

On every read (`GET tags/<room_id>/`, `GET tag/<id>/`, WebSocket `room_tags`/`tag`) the rule reads the current values of all inputs **of this room** and takes the `value` of the condition they satisfy. It is recalculated when any input changes, even if the others did not. A `tag` subscription to a composite tag reacts to a change of an input on any device in the room, including one added to it after the subscription.

An input without a value (the tag is not in the room, the value is `null`, or several devices in the room have a tag with this name) matters only if no condition matched without it. Since conditions do not overlap, a match without this input is unambiguous: with `power = 0` the value of `fcumode` is `0` even if `AC Mode` is missing. Otherwise `on_missing` applies. In the Tags API a value that cannot be computed goes out as `null` (as with regular rules).

### Virtual tags

- If the room has **exactly one** physical tag named `output.tag_name` (for a rule of a `device` profile, on that device), the composite computes its `value`, `tag_ranges` and `updated_at` (the time of the last input change). `id` stays the id of the physical tag.
- If the room has several tags with this name, or only another device has it (for a rule of a `device` profile), the composite computes nothing: a virtual tag would repeat a name the room already has. A warning is logged.
- Otherwise the room gets a **virtual tag** if it has at least one input of the rule. Its fields: `id` (a stable UUID: the room id XOR a hash of the rule `id`, the room is found by it in one query), `tag_name`, `value`, `updated_at` (the latest update time among the inputs), `tag_type` (from `output.tag_type`), `tag_ranges` and `"virtual": true`. Virtual tags go to the end of the list, by `tag_name`.
- A virtual tag is available wherever a regular one is: `GET tags/<room_id>/`, `GET`/`PUT tag/<id>/`, WebSocket `room_tags` and `tag`. A `tag` subscription to a composite tag pushes it when any input on the room's devices changes.

The field with the tag name in the Tags API is called `tag_name` (not `key_name`), as for all tags.

### Scopes

Composite rules follow the same chain as regular ones: the rule of a `device` profile → `room_type` → the integration's profile. A more specific rule replaces a less specific one with the same `id` **or** the same `output.tag_name`, so one output name has one rule in a room. A rule of a `device` profile reads inputs only from the profile device it applies to. If the profiles of two devices in one room have rules with the same `id` or the same output, the first one applies (by device id) and a warning is logged. If a tag name has both a composite and a regular rule from different profiles, the composite applies. Specific profiles work only while the integration has a `mapping_profile`.

### Reverse conversion (integrator → GRMS)

`PUT tag/<id>/` with `{"value": 2}` for a composite tag:

1. The value is converted to `output.value_type` and looked up among `actions[].value`. If it is not found, `on_no_match` applies: `skip` gives 200 with `skipped: true`, otherwise 400 `unmapped`.
2. **Before the first RPC** every write is checked: the input tag is in the room exactly once (otherwise 400 `missing_input` or `ambiguous_source`), the value is allowed by `tag_ranges` of the tag from `TAG_TYPES` (400 `invalid`) and there is a column to store the value (400 `type`).
3. The writes run in the order of `set`. Each one is a `setAttribute`/`setTelemetry` RPC that waits for the device's reply (the timeout is the same as for a regular `PUT`). The value is saved only if the device accepted it.
4. If a required write (`required: true`) fails, the rest are not run (`not_run`). A failed optional write does not stop the chain.

The 400 response: `{"value": ["…"], "code": "invalid", "field": "set.mode"}`.

Only one write of a composite tag runs at a time. While the chain is running, another `PUT` of the same tag gets 409 `{"detail": "Another write of this tag is in progress.", "code": "busy"}` and sends nothing: two chains do not mix their writes. The lock is released when the chain ends (after 120 s at the latest).

The response when it runs:

```json
{
  "tag": { "id": "…", "tag_name": "fcumode", "value": 2, "virtual": true, "…": "…" },
  "actions": [
    { "alias": "mode", "tag_name": "AC Mode", "source": "telemetry", "value": "Cool", "required": true,
      "tag_id": "…", "device": "…", "status": "ok", "rpc": { "success": true } },
    { "alias": "power", "tag_name": "AC ON OFF", "source": "telemetry", "value": 1, "required": true,
      "tag_id": "…", "device": "…", "status": "failed", "rpc": { "data": { "success": false, "msg": "Timeout error" } } }
  ],
  "success": false,
  "partial": true
}
```

| Case                                             | Code | `success` | `partial` |
| ------------------------------------------------ | --- | --------- | --------- |
| All writes passed                                | 200 | `true`    | `false`   |
| Only an optional write failed                    | 200 | `true`    | `false`   |
| A required write failed, some before it were `ok` | 502 | `false`  | `true`    |
| The very first required write failed             | 502 | `false`   | `false`   |

`status` of a write: `ok`, `failed` (the device refused or did not answer), `not_run` (not run after an error). Writes with the status `ok` are already applied on the device and in the database, they are not rolled back. On `partial: true` the integrator can see from `actions` what exactly changed, and in `tag` the actual value after the write.

## Test Mapping API

`POST /api/v1/services/mapping-test/` (JWT, permission `services.view_mappingprofile`) runs one value through a rule. **Nothing is saved and no RPC is sent**: tags, telemetry, attributes, profiles and subscriptions do not change. All types are supported: `enum` (including boolean/value mapping through enum), `range`, `linear`, `passthrough` and composite.

### Request

| Field                         | Description                                                                                                                            |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `direction`                   | `to_external` (GRMS → integrator) or `to_grms` (integrator → GRMS). Required                                                           |
| `rule`                        | An unsaved regular rule (like an element of `rules`)                                                                                   |
| `composite_rule`              | An unsaved composite rule (like an element of `composite_rules`)                                                                       |
| `profile`                     | A saved profile + `tag_name` (regular rule) or `composite_id`                                                                          |
| `integration`                 | An integration + `tag_name` or `composite_id`: the rule the integration applies along the chain device → room_type → tenant is used     |
| `room` / `device`             | Context (one of the two): selects the effective rule; for composite, where to take live input values and which tags the writes would go to. For a composite from a `device` profile the device must belong to the profile, and the room must have exactly one device of the profile (otherwise 400) |
| `value`                       | The value: a GRMS one for `to_external`, the integrator's one for `to_grms`. Not needed for composite `to_external`                    |
| `inputs`                      | Composite `to_external`: input values by alias. If not sent, the room's current values are read (`room`/`device` is required)          |
| `tag_ranges`                  | Regular rule: `tag_ranges` of the tag in the GRMS format; checked with `to_grms`, converted with `to_external`                         |

The source of the rule is exactly one of `rule`, `composite_rule`, `profile`, `integration`.

### Response

If the test ran, it is always 200, with the outcome in `success`. 400: the request is malformed (no `direction`, two rule sources, the saved rule was not found), 404: a profile, integration, room or device of another hotel.

```json
{
  "success": true,
  "direction": "to_grms",
  "input": 2,
  "result": null,
  "actions": [
    { "alias": "mode", "tag_name": "AC Mode", "source": "telemetry", "value": "Cool", "required": true },
    { "alias": "power", "tag_name": "AC ON OFF", "source": "telemetry", "value": 1, "required": true }
  ],
  "skipped": false,
  "errors": [],
  "warnings": [],
  "rule": { "source": "inline" }
}
```

- `result`: the converted value (for composite `to_grms` it is `null`, with `actions` instead).
- `actions`: the writes a composite `to_grms` would run, in order. With `room`/`device` each has `tag_id` and `device`, and they are checked against `tag_ranges` of the tags.
- `skipped`: the rule skips the value (`on_invalid: skip`, `on_no_match: skip`, `on_missing: skip`). For composite the reason is in `warnings`.
- `tag_ranges`: for a regular `to_external` with `tag_ranges`, the ranges in the integrator's format.
- `unavailable`: for composite `to_external` with live inputs, alias → `missing_input` / `ambiguous_source`.
- `rule`: where the rule came from: `{"source": "inline"}`, `{"source": "profile", "profile", "scope"}` or `{"source": "integration", "integration", "scope"}`.

### Errors

Each error and warning is `{"field", "code", "message"}`. `field` is a path in the request body, so that the error can be shown next to the form field.

| `code`             | When                                                                                  | Example `field`                           |
| ------------------ | ------------------------------------------------------------------------------------- | ----------------------------------------- |
| `config`           | Invalid rule configuration                                                            | `rule.transform.grms.min`                 |
| `conflict`         | Overlapping conditions, or an action that reads back as another value                 | `composite_rule.conditions[3]`            |
| `type`             | Wrong value type                                                                      | `value`                                   |
| `direction`        | The rule does not work in this direction                                              | `direction`                               |
| `unmapped`         | No enum pair, matching condition or action                                            | `value`, `inputs`                         |
| `invalid`          | The value is out of range (`range`, `tag_ranges`) with `reject`                       | `value`, `set.mode`                       |
| `missing_input`    | The input has no value or tag in the room                                             | `inputs.mode`                             |
| `ambiguous_source` | Several devices in the room have the input tag                                        | `inputs.mode`                             |

Warnings: `round_trip` (the writes of the action determine no condition, a round-trip check is impossible), `unknown_alias` (`inputs` has an extra alias), `const` (the value may have been replaced with `on_invalid_value`).

```json
{
  "success": false,
  "direction": "to_external",
  "input": { "power": 1 },
  "result": null,
  "actions": null,
  "skipped": false,
  "errors": [{ "field": "inputs.mode", "code": "missing_input", "message": "Input 'mode' has no value." }],
  "warnings": [],
  "rule": { "source": "inline" }
}
```

## UI recommendations

Three screens are enough for the setup: the profile list, the profile editor and the profile selector in the integration card. This is a suggestion, not an API requirement.

1. **Profile list** (`GET mapping-profiles/`): a table with `name`, `integrator`, scope, number of rules; search, filter by integrator, sorting. Warn before deletion: integrations with this profile will start returning GRMS values.
2. **Profile editor**: a header (`name`, `integrator`) and the list of rules. Everything is saved as a whole with one `PUT`, so the form has to hold all rules and send them together.
   - `tag_names` is a multiselect with free input and suggestions from tag keys; do not offer names taken by other rules of the profile.
   - For `enum`, a table of pairs: the GRMS value on the left, the integrator's value on the right.
   - For `range`, two min/max/step scales and an `invert` checkbox; for `linear`, a list of operations.
   - Offer `clamp` only for a numeric `value_type`; with `const` show the `on_invalid_value` field (a GRMS value, with suggestions from `tag_ranges` of the tag).
   - Show 400 errors next to the rule by its index in `rules`.
   - The header has the scope and, for `room_type`/`device`, its targets (a multiselect; do not offer targets taken by other profiles of the integrator). Specific profiles of an integrator: `GET mapping-profiles/?integrator=<name>&scope=room_type` (or `device`).
3. **Integration card**: a `mapping_profile` selector with `tenant` profiles of the same integrator (`GET mapping-profiles/?scope=tenant&integrator=<name>`), the "No profile" option = `null`.
