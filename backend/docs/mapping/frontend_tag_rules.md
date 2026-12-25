# Value Mapping: rules by tag and profile scopes, a task for the frontend

The full description of the mechanism is in [value_mapping.md](value_mapping.md); this is only what the frontend needs.

## Data model

### Profile

```json
{
  "id": "6f1c…",
  "name": "Standart",
  "integrator": "hoteza",
  "scope": "tenant",
  "room_type": null,
  "device": null,
  "integrations": ["a1b2c3d4-…"],
  "rules": [ … ],
  "created_at": "…",
  "updated_at": "…"
}
```

| Field          | Write         | Description                                                                          |
| -------------- | ------------- | ------------------------------------------------------------------------------------ |
| `name`         | yes           | Unique within the hotel                                                              |
| `integrator`   | yes           | Integrator name (`hoteza`)                                                           |
| `scope`        | no            | `tenant` (default), `room_type`, `device`                                            |
| `room_type`    | —             | room type uuid; required with `scope: room_type`, otherwise `null`                   |
| `device`       | —             | device uuid; required with `scope: device`, otherwise `null`                         |
| `rules`        | yes           | All rules of the profile; `PUT` replaces them as a whole                             |
| `integrations` | read-only     | ids of integrations that use the profile as `mapping_profile` (`tenant` only)        |

### Rule

```json
{
  "tag_names": ["dimmer", "dimmer_2"],
  "external": { "value_type": "integer" },
  "transform": {
    "type": "range",
    "grms": { "min": 0, "max": 255 },
    "external": { "min": 0, "max": 100, "step": 10 }
  },
  "direction": "both",
  "on_invalid": "const",
  "on_invalid_value": 0
}
```

| Field                 | Required      | Values                                                                                                              |
| --------------------- | ------------- | ------------------------------------------------------------------------------------------------------------------- |
| `tag_names`           | yes           | Non-empty list of tag keys, up to 255 characters each. A name is not repeated in a rule or across profile rules     |
| `external.value_type` | yes           | `integer`, `number`, `string`, `boolean`                                                                            |
| `transform`           | yes           | `enum`, `range`, `linear`, `passthrough`; the fields are as before, see [value_mapping.md](value_mapping.md#rule-format) |
| `direction`           | no, `both`    | `both`, `to_external` (read only), `to_grms` (write only)                                                           |
| `on_invalid`          | no, `reject`  | `reject`, `skip`, `clamp` (numeric `value_type` only), `const`                                                      |
| `on_invalid_value`    | with `const`  | The GRMS value written instead of an invalid one. With any other `on_invalid` it must be `null` or absent           |

## How a rule is chosen

One rule can cover several tags. A tag gets the first rule whose `tag_names` contains its name, along this chain:

1. the profile of the tag's device (`scope: device`);
2. the profile of the type of the room the device is in (`scope: room_type`);
3. the profile of the integration (the integration's `mapping_profile`, `scope: tenant`).

Important for the UI:

- Specific profiles (`room_type`, `device`) do not need to be attached to an integration: they apply to their integrator's integration in the hotel by themselves.
- Specific profiles work **only while the integration has a `mapping_profile`**. "No profile" (`null`) turns the mapping off entirely.
- A specific profile only needs the rules that differ from the integration's profile.
- A specific profile can replace a rule but not cancel it. A tag without a rule in the whole chain goes as is.
- An integrator has one profile per target (room type or device) in a hotel.

## Endpoints

All under `/api/v1/services/`, JWT, only data of the user's hotel (anything else is 404).

| Method and path                 | What it does                                           | Permission              |
| ------------------------------- | ------------------------------------------------------ | ----------------------- |
| `GET mapping-profiles/`         | List                                                   | `view_mappingprofile`   |
| `POST mapping-profiles/`        | Create (201)                                           | `add_mappingprofile`    |
| `GET mapping-profiles/<id>/`    | One profile                                            | `view_mappingprofile`   |
| `PUT mapping-profiles/<id>/`    | Replace the profile and all rules                      | `change_mappingprofile` |
| `DELETE mapping-profiles/<id>/` | Delete (204); `mapping_profile` of integrations → `null` | `delete_mappingprofile` |
| `PUT integration/<id>/`         | The `mapping_profile` field: id of a `tenant` profile or `null` | `change_integration` |

List parameters: `page`, `size` (default 50, maximum 500), `search` (substring in `name`), `integrator`, `scope`, `sort_by`.

Useful requests:

- profiles to choose from in the integration card: `GET mapping-profiles/?integrator=hoteza&scope=tenant`;
- specific profiles of an integrator: `GET mapping-profiles/?integrator=hoteza&scope=device` (or `room_type`);
- `tag_names` suggestions for a device profile: `GET device/<device_id>/tag-types/` returns the device's tags from `TAG_TYPES`.

## 400 errors

| Situation                                                    | Response                                                                              |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| The name is taken                                            | `{"name": ["A mapping profile with this name already exists."]}`                      |
| No target for the scope                                      | `{"device": ["Required for the device scope."]}`                                      |
| An extra target                                              | `{"room_type": ["Must be empty for the tenant scope."]}`                              |
| The integrator already has a profile for this target         | `{"device": ["The integrator already has a profile for it."]}`                        |
| A tag name in two rules or twice in one                      | `{"rules": ["Duplicate tag names: ['dimmer']."]}`                                     |
| Empty `tag_names`                                            | `{"rules": [{"tag_names": ["This list may not be empty."]}, {}]}`                     |
| An empty name in `tag_names`                                 | `{"rules": [{"tag_names": {"0": ["This field may not be blank."]}}, {}]}`              |
| An error in one rule (by index in `rules`)                   | `{"rules": [{"non_field_errors": ["on_invalid const needs on_invalid_value."]}, {}]}` |
| `PUT`: the profile is attached to another integrator's integration | `{"integrator": ["The profile is used by another integrator."]}`                |
| `PUT`: an attached profile is switched to `room_type`/`device` | `{"scope": ["The profile is used by integrations: it stays tenant."]}`              |
| `PUT integration/<id>/` with another integrator's profile    | `{"mapping_profile": ["The profile belongs to another integrator."]}`                 |
| `PUT integration/<id>/` with a `room_type`/`device` profile  | `{"mapping_profile": ["Only a tenant profile can be attached."]}`                     |

## Screens

1. **Profile list.** Columns: `name`, `integrator`, scope (for `room_type`/`device`, the target's name), number of rules. Filters: integrator, scope; search; sorting. When deleting a `tenant` profile with non-empty `integrations`, warn that the integrations will start returning GRMS values and the specific profiles will stop working.
2. **Profile editor.**
   - Header: `name`, `integrator`, a scope switch; for `room_type` a room type selector, for `device` a device selector. If `integrations` is not empty, the scope cannot be changed (disable the switch).
   - The rule list, saved with one `PUT` containing all rules.
   - `tag_names` is a multiselect with free input and suggestions; do not offer names taken by other rules of the profile. In the rule list show the names separated by commas.
   - `on_invalid`: show `clamp` only for a numeric `value_type`; with `const` show the required `on_invalid_value` field and clear it when another option is chosen.
   - Rule errors go to the rule by its index.
   - For a specific profile, a hint: "The rules of this profile replace the rules of the integration's profile for the same tags".
3. **Integration card.** A `mapping_profile` selector with `tenant` profiles of the same integrator, the "No profile" option = `null`. Below are the integrator's specific profiles (links to the editor) with a note that they work only while a profile is selected.
4. **Device / room type card** (optional). A "Mapping profile" link to the profile with this target, or a "Create" button that prefills `scope` and the target.
