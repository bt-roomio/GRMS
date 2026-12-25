# Global Settings for the frontend

Everything needed to build the global settings template screens: which requests to send, what comes
back, how to build the filters and which pitfalls there are.

The server side (how a template is written to attributes, sent to devices, how the status is computed)
is described in [`global-settings.md`](global-settings.md), which is referenced from here.

## Contents

1. [Getting started and screen map](#1-getting-started-and-screen-map)
2. [General API rules and permissions](#2-general-api-rules-and-permissions)
3. [Templates](#3-templates)
4. [Rooms page](#4-rooms-page)
5. [Applying a template](#5-applying-a-template)
6. [TypeScript types and client](#6-typescript-types-and-client)
7. [Pitfalls and acceptance checklist](#7-pitfalls-and-acceptance-checklist)

---

## 1. Getting started and screen map

**Base URL**: `https://<api-host>/api/v1/main/global-settings/`. The token is a regular JWT
(`POST /api/v1/users/access-token/`), header `Authorization: Bearer <access>`.

**Swagger**: `/api/v1/swagger/`, tag `main`.

| Screen / element | What it shows | Endpoints |
| --- | --- | --- |
| **Template list** | A table: name, how many times applied, modification date | `GET templates/` |
| **Template editor** | Name + `config` editor | `GET/POST templates/`, `GET/PUT/DELETE templates/<id>/` |
| **Rooms page** | Rooms with devices: filters, the device and the template with its status | `GET rooms/` |
| **Apply dialog** | Choose a template and apply it to the selected rooms | `GET templates/`, `POST apply-preset/` |

The minimum that is already useful: the template list + the editor + the rooms page with selection and
an "Apply" button.

---

## 2. General API rules and permissions

### 2.1. Errors

`400`: validation errors in the DRF format, show them next to the corresponding field:

```json
{"name": ["Global settings template with name 'Default' already exists."]}
```

`403`: no permission, `404`: no such template (or it belongs to another tenant).

### 2.2. Pagination

Only the template list has it: `page` (from `1`) and `size` (`1`–`200`, default `50`). The response is
`{"count": N, "results": [...]}`, the number of pages is `Math.ceil(count / size)`.

The rooms page is **not paginated**: an array of all rooms matching the filter comes back.

### 2.3. Repeated parameters

`sort_by`, `blocks` (and `room_types` if you like) are passed by **repeating the key**:

```text
?blocks=1:1,2&blocks=2&sort_by=-used
```

By default Axios sends arrays as `blocks[]=...`, which the server **will not read**. You need a
`paramsSerializer` or `URLSearchParams` with `append()` (see [6.2](#62-client)).

### 2.4. Permissions and element visibility

| Action | Permission |
| --- | --- |
| See the list and the templates | `main.view_globalsettingstemplate` |
| "Create" button | `main.add_globalsettingstemplate` |
| "Save" button in the editor | `main.change_globalsettingstemplate` |
| "Delete" button | `main.delete_globalsettingstemplate` |
| Rooms page | `main.view_room` + `main.view_globalsettingstemplate` |
| "Apply" button | `main.view_globalsettingstemplate` + `shuttle.add_attributerpc` |

The `TENANT_ADMIN` role has all of them. Hide the buttons according to the user's permissions, but still
handle `403`.

---

## 3. Templates

### 3.1. List

```http
GET /api/v1/main/global-settings/templates/?search_field=name&search_value=res&sort_by=-used&page=1&size=50
```

| Parameter | Values |
| --- | --- |
| `search_field` | Only `name` |
| `search_value` | Substring, case-insensitive |
| `sort_by` | `created_at`, `-created_at` (default), `name`, `-name`, `used`, `-used` |

Table columns: `name`, `used` ("Applied N times"), `updated_at`. `used` grows by 1 per
application, not per room.

### 3.2. Creating and editing

```http
POST /api/v1/main/global-settings/templates/
{"name": "Default hotel", "config": {"timezone": 5, "guest_auto_block": true}}
```

```http
PUT /api/v1/main/global-settings/templates/<id>/
{"name": "Default hotel", "config": {"timezone": 3}}
```

- `name` is required **both in `POST` and in `PUT`**. Always send the name from the form.
- `config` may be left out of `PUT` if it was not changed. That way rooms do not lose the
  `up_to_date` status (see [3.3](#33-what-changing-config-does)).
- The name is unique within the tenant, **case-insensitively**, and is trimmed: `" default "` and `Default` are
  the same name.
- `config` can only be a JSON object. An array or a string → `400 Config must be a JSON object.`
- `used`, `config_updated_at`, `created_at`, `updated_at` are read-only.

### 3.3. What changing `config` does

Changing `config` **does not send it to the devices**. It only switches all rooms with this
template to the `outdated` status. For the settings to reach the devices the template has to be applied again.

Renaming does not change the status.

After a changed `config` is saved, it is worth showing a hint: "The template has changed. Apply it
to the rooms again to update the devices", with a link to the rooms page that finds these rooms.

### 3.4. Deletion

`DELETE templates/<id>/` → `204`. The devices do not change: the rooms that had it will show
`status: "deleted"`. Ask for confirmation before deleting and warn about this.

### 3.5. The `config` editor

- **Value types matter**: the device gets exactly what is in the JSON. `true` ≠ `"true"`, `5` ≠ `"5"`.
  If the editor field is an `<input>`, convert the value to the right type before sending.
- **Integers and decimals**: in JS `22.0` is serialized as `22`, which becomes an integer (`long_v`) on the server.
  If the device needs a decimal type, the value has to be really fractional (`22.5`).
- **`null` is ignored**: a key with the value `null` is not written to the devices. Do not use
  `null` as "reset".
- **A removed key stays on the devices.** If a key is removed from the template and the template is applied again,
  the devices keep the old value. It is worth a warning in the editor.

---

## 4. Rooms page

### 4.1. Request

```http
GET /api/v1/main/global-settings/rooms/?room_types=<id1>,<id2>&blocks=1:1,2&blocks=2&search_field=number&search_value=10
```

The response is an array sorted by block, floor and number:

```json
[
  {
    "id": "5e1f2a3b-...",
    "number": "101",
    "floor": "1",
    "block": "A",
    "room_type": {"id": "7a8b9c0d-...", "title": "Standard"},
    "device": {"id": "2b3c4d5e-...", "name": "RCU-101"},
    "template": {"id": "9b0c7e2a-...", "name": "Default hotel", "status": "up_to_date"}
  }
]
```

`room_type` and `template` can be `null`. The server does not return rooms without active
devices, so `device` is always there: no separate "no device" state is needed.

### 4.2. Filter by blocks and floors

The `blocks` parameter is repeated for each rule, the rules are combined with OR:

| Rule | What it selects |
| --- | --- |
| `1:1,2,3` | Block `1`, floors `1`, `2`, `3` |
| `2` | The whole block `2` |
| `:1,2` | Floors `1` and `2` in all blocks |

An empty rule `:` → `400`. No rules means no filter.

Building it from a "block → floors" tree with checkboxes:

```ts
type BlockSelection = {
  allBlocks: Set<string>;               // the block is checked as a whole
  floors: Map<string, Set<string>>;     // block → checked floors
  floorsEverywhere: Set<string>;        // floors "in all blocks"
};

function blocksParams(sel: BlockSelection): string[] {
  const rules: string[] = [];
  for (const block of sel.allBlocks) rules.push(block);
  for (const [block, floors] of sel.floors) {
    if (!sel.allBlocks.has(block) && floors.size) rules.push(`${block}:${[...floors].join(",")}`);
  }
  if (sel.floorsEverywhere.size) rules.push(`:${[...sel.floorsEverywhere].join(",")}`);
  return rules;
}
```

Take the blocks and floors for the tree from the rooms themselves (the first request without filters) or from the
existing room list of the tenant.

If a block or floor name contains `:` or `,`, the rule will not be parsed. It is better not to offer
such values in the filter.

### 4.3. Filter by room types

`room_types=<id1>,<id2>`, comma-separated or by repeating the key. Combined with `blocks` with AND.

### 4.4. Search

`search_field` + `search_value`, only as a pair:

| `search_field` | Searches by |
| --- | --- |
| `number` | Room number |
| `floor` | Floor |
| `block` | Block |
| `room_type` | Type title |
| `device` | Name of the device **shown** in the row |

Substring, case-insensitive: `floor` + `1` finds floors `1`, `10`, `11`. For an exact choice of floors
use `blocks`. The search is combined with the filters with AND.

The list is not paginated, so the search can run right on input with a ~300 ms debounce. Do not
send `search_field` without `search_value` (an empty input = send neither).

### 4.5. The "Template" column and statuses

| `template` / `status` | What to show |
| --- | --- |
| `null` | "—", no template was applied |
| `up_to_date` | Template name, green badge "Up to date" |
| `outdated` | Template name, yellow badge "Outdated" + hint "The template was changed after it was applied" |
| `deleted` | "Template deleted", grey badge; `name` = `null`, there is nothing to show |

`up_to_date` is the state on the server, not a confirmation from the device: the device may have been
offline. Do not write "Applied on the device".

The template and status belong to the **shown** device (the `device` column).

A useful quick filter is "Outdated": the server does not provide it, filter on the client by
`template?.status === "outdated"`. The list is not paginated, so this is correct.

---

## 5. Applying a template

### 5.1. Request

```http
POST /api/v1/main/global-settings/apply-preset/
{"room_ids": ["5e1f2a3b-...", "..."], "template_id": "9b0c7e2a-..."}
```

```json
{"devices": ["2b3c4d5e-...", "..."]}
```

`devices` are all active devices of the selected rooms the template was written to. An empty array
is possible only if the devices were deactivated after the page was loaded.

### 5.2. UI flow

1. The user selects rooms in the table (checkboxes + "Select all matching the filter").
2. The "Apply template" button → a dialog with the template list (`GET templates/?size=200`).
3. Confirmation: "Apply "Default hotel" to 24 rooms?".
4. `POST apply-preset/`. Disable the button during the request to avoid applying twice.
5. A toast based on the response:
   - `devices.length > 0` → "Template sent to N devices";
   - `devices.length === 0` → "The selected rooms have no devices" (a rare case, see 5.1).
6. Request `GET rooms/` again with the same filters: the rooms will have the new template with the status
   `up_to_date`. The attributes are written before the response, so the data is already fresh.

### 5.3. What the user needs to know

- The template is written to **all** active devices of the room, not only to the shown one.
- Sending to devices is asynchronous, there is no confirmation. If a device was offline, delivery is not
  guaranteed, and the status on the page will not show it.
- Keys of the previous template that the new one does not have stay on the devices.

### 5.4. Errors

| Response | What to do |
| --- | --- |
| `400 {"room_ids": ["Rooms not found: <id>, ..."]}` | The rooms were deleted or deactivated. Refresh the list and clear the selection. Nothing was applied |
| `400 {"template_id": ["Global settings template not found."]}` | The template was deleted. Refresh the template list in the dialog |
| `400 {"room_ids": ["This list may not be empty."]}` | Do not allow "Apply" without a selection |
| `403` | No `shuttle.add_attributerpc`. The button should have been hidden |

---

## 6. TypeScript types and client

### 6.1. Types

```ts
export interface GlobalSettingsTemplate {
  id: string;
  name: string;
  config: Record<string, unknown>;
  used: number;
  config_updated_at: string; // ISO 8601
  created_at: string | null;
  updated_at: string | null;
}

export interface GlobalSettingsTemplatePayload {
  name: string;
  config?: Record<string, unknown>; // may be left out of PUT
}

export interface Paginated<T> {
  count: number;
  results: T[];
}

export type TemplateStatus = "up_to_date" | "outdated" | "deleted";

export interface GlobalSettingsRoom {
  id: string;
  number: string;
  floor: string;
  block: string;
  room_type: { id: string; title: string } | null;
  device: { id: string; name: string }; // rooms without devices are not returned
  template: { id: string; name: string | null; status: TemplateStatus } | null;
}

export type RoomSearchField = "number" | "floor" | "block" | "room_type" | "device";

export interface GlobalSettingsRoomFilters {
  room_types?: string[];
  blocks?: string[]; // rules "1:1,2" | "2" | ":1,2"
  search_field?: RoomSearchField;
  search_value?: string;
}

export interface ApplyTemplatePayload {
  room_ids: string[];
  template_id: string;
}

export interface ApplyTemplateResponse {
  devices: string[];
}
```

### 6.2. Client

```ts
const BASE = "/api/v1/main/global-settings";

function toQuery(params: Record<string, string | number | string[] | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "") continue;
    if (Array.isArray(value)) value.forEach((item) => query.append(key, item));
    else query.set(key, String(value));
  }
  return query.toString();
}

export const globalSettingsApi = {
  listTemplates: (params: { search_value?: string; sort_by?: string[]; page?: number; size?: number }) =>
    http.get<Paginated<GlobalSettingsTemplate>>(
      `${BASE}/templates/?${toQuery({ ...params, search_field: params.search_value ? "name" : undefined })}`,
    ),
  getTemplate: (id: string) => http.get<GlobalSettingsTemplate>(`${BASE}/templates/${id}/`),
  createTemplate: (body: GlobalSettingsTemplatePayload) =>
    http.post<GlobalSettingsTemplate>(`${BASE}/templates/`, body),
  updateTemplate: (id: string, body: GlobalSettingsTemplatePayload) =>
    http.put<GlobalSettingsTemplate>(`${BASE}/templates/${id}/`, body),
  deleteTemplate: (id: string) => http.delete(`${BASE}/templates/${id}/`),

  listRooms: ({ search_field, search_value, ...filters }: GlobalSettingsRoomFilters) =>
    http.get<GlobalSettingsRoom[]>(
      `${BASE}/rooms/?${toQuery({
        ...filters,
        // only as a pair, otherwise the API answers 400
        ...(search_field && search_value ? { search_field, search_value } : {}),
      })}`,
    ),

  apply: (body: ApplyTemplatePayload) => http.post<ApplyTemplateResponse>(`${BASE}/apply-preset/`, body),
};
```

`http` is your axios/fetch client with the token. The query string is built by hand, so no
`paramsSerializer` settings are needed.

---

## 7. Pitfalls and acceptance checklist

### 7.1. Pitfalls

| Pitfall | How to avoid it |
| --- | --- |
| Axios sends `blocks[]=...` | Build the query with `URLSearchParams.append` |
| `PUT` without `name` → `400` | Always send the name |
| A `config` change "was not applied" | It is not supposed to be: the rooms became `outdated`, apply the template again |
| `22.0` is sent as an integer | Keep decimal values really fractional, or as a string if the firmware expects it |
| `null` in `config` resets nothing | Do not use `null` as a setting value |
| Searching `floor=1` finds `10`, `11` | For an exact choice of floors use `blocks=:1` |
| Applied twice by a double click | Disable the button during the request |
| `search_field` without `search_value` → `400` | Send them only as a pair |

### 7.2. Checklist

- [ ] Template list: search by name, sorting by name/usage/date, pagination.
- [ ] Creating a template without `config` works, a duplicate name shows an error at the field.
- [ ] Renaming does not change the status of rooms; changing `config` makes them `outdated`.
- [ ] Deletion asks for confirmation, rooms show "Template deleted".
- [ ] Filter by blocks/floors: a whole block, floors in a block, floors in all blocks, combinations.
- [ ] Filter by room types and search by five fields; everything combines with AND.
- [ ] The "Template" column shows all four states (`null`, `up_to_date`, `outdated`, `deleted`).
- [ ] Applying: confirmation, disabled button, a toast based on `devices.length`, rooms requested again.
- [ ] Buttons are hidden without permissions, `403` is handled.
