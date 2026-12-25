# Alarms for the frontend

Everything needed to build the alarm screens: which requests to send where, what comes back,
how to keep the list live and how the rule builder works.

The server side (how rules are evaluated, what `DURATION` is, how the gateway cascade works)
is described in [`alarms.md`](alarms.md), which is referenced from here, but you do not have to read all of it.

## Contents

1. [Getting started and screen map](#1-getting-started-and-screen-map)
2. [General API rules and permissions](#2-general-api-rules-and-permissions)
3. [Alarm screens](#3-alarm-screens)
   - [3.1. Table and filters](#31-table-and-filters)
   - [3.2. Live updates (WebSocket)](#32-live-updates-websocket)
   - [3.3. Card and actions](#33-card-and-actions)
   - [3.4. Counters for the dashboard](#34-counters-for-the-dashboard)
4. [Rule builder](#4-rule-builder)
5. [Notification settings and the device toggle](#5-notification-settings-and-the-device-toggle)
6. [TypeScript types](#6-typescript-types)
7. [Pitfalls and acceptance checklist](#7-pitfalls-and-acceptance-checklist)

---

## 1. Getting started and screen map

What you need for the first request, and which screens are to be built.

### 1.1. Where to start

**Base URL**: `https://<api-host>/api/v1/`. Alarms live under `alarms/`, rules inside it
under `alarms/rules/`, notification settings in `main/notification-settings/`.

**Token.** Login is the project's regular JWT endpoint:

```http
POST /api/v1/users/access-token/
Content-Type: application/json

{"email": "engineer@hotel.uz", "password": "..."}
```

```json
{ "access": "eyJhbGciOiJIUzI1NiIs...", "refresh": "eyJhbGciOiJIUzI1NiIs..." }
```

Refresh: `POST /api/v1/users/refresh-token/` with `{"refresh": "..."}`. The access token payload
has `user_id`, `email`, `tenant_id`, `is_superuser`, `tenant_group_admin`; permissions are
**not** there, see [2.6](#26-permissions-and-element-visibility).

**The first request**, active alarms:

```bash
curl -s "https://<api-host>/api/v1/alarms/?status=ACTIVE&size=20" \
  -H "Authorization: Bearer $ACCESS"
```

**Swagger**: `/api/v1/swagger/`, ReDoc: `/api/v1/redoc/`. Tags `alarms` and `main`. The WebSocket stream `alarms` is in AsyncAPI: `/api/v1/asyncapi/`.
The schema in JSON: `/api/v1/schema/?format=json`.

### 1.2. Which screens are needed

| Screen / element                            | What it shows                                                                     | Endpoints and streams                                                                                              |
| ------------------------------------------- | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| **Alarms**: a table with filters            | Active alarms and the journal of cleared ones (one list, only the `status` filter differs) | `GET alarms/`, WS stream `alarms`, `GET alarms/types/` for the type dropdown                              |
| **Alarm card**                              | Details, comment history, action buttons                                          | `GET alarms/<id>/`, `GET/POST alarms/<id>/comments/`, `POST alarms/<id>/{ack,clear,assign}/`                       |
| **Bulk actions** in the table               | Acknowledge/clear the selected ones                                               | `POST alarms/bulk/ack/`, `POST alarms/bulk/clear/`                                                                 |
| **Dashboard tiles**                         | How many are active, how many unacknowledged, a breakdown by severity and type    | `GET alarms/summary/`                                                                                              |
| **"Alarms" tab in the device card**         | Alarms of the device, including the alarm of its gateway                          | `GET alarms/?device=<id>`                                                                                          |
| **"Alarms" tab in the room card**           | Alarms of the room's devices                                                      | `GET alarms/?room=<id>`                                                                                            |
| **Rule builder** | Rule editor: conditions, thresholds, schedules | `GET/POST alarms/rules/`, `GET/PUT/DELETE alarms/rules/<id>/`, `POST alarms/rules/bulk/`, `POST alarms/rules/preview/`, `GET alarms/rule-templates/`, `GET alarms/available-keys/` |
| **Settings → Notifications**                | Telegram, WhatsApp and email of the tenant                                        | `GET/PUT main/notification-settings/`                                                                              |
| **Toggle in the device card**               | "Notify about lost connection"                                                    | the `notify_on_offline` field in `GET/PUT main/device/<id>/`                                                       |

The minimum that is already useful: the alarm table + the card + `ack`/`clear`. The rule builder
can be the second iteration; until then rules are created through Swagger.

---

## 2. General API rules and permissions

### 2.1. Headers

```http
Authorization: Bearer <access>
Content-Type: application/json
```

### 2.2. Pagination

All lists except comments are paginated:

| Parameter | Value                                  |
| -------- | --------------------------------------- |
| `page`   | Page number, from `1`. Default `1`      |
| `size`   | Page size, default `15`                 |

Response:

```jsonc
{ "count": 137, "results": [/* ... */] }
```

`count` is the total number of records matching the filter, there are no `next`/`previous` links: compute the number of
pages as `Math.ceil(count / size)`.

### 2.3. List parameters

They are repeated, not joined with commas:

```text
?severity=CRITICAL&severity=MAJOR&alarm_type=Device%20Offline&sort_by=-start_ts
```

`URLSearchParams` with `append()` does this by itself:

```ts
const query = new URLSearchParams();
query.set("status", "ACTIVE");
["CRITICAL", "MAJOR"].forEach((s) => query.append("severity", s));
```

### 2.4. Dates

- Responses have ISO 8601 in **UTC**: `"2026-09-14T10:18:00.412305Z"`. Microseconds are there, `new Date()`
  can handle them.
- Filters accept ISO 8601 with a zone: `2026-09-14T00:00:00+05:00`. In the query string `+`
  must be encoded as `%2B`, otherwise it becomes a space and the request fails with `400`.
  `URLSearchParams` encodes it correctly, joining strings by hand does not.
- The `created_at` field is **Unix time in milliseconds** (a number), not a string. This is a general quirk of
  the project: `start_ts`/`end_ts`/`ack_ts`/`clear_ts` are ISO strings, `created_at` is a number.
- Show the time in the hotel's time zone. It is in the tenant settings
  (`additional_info.general_settings.timezone`) as a whole number of hours; the server uses the same offset
  in Telegram notifications.

### 2.5. Response codes

| Code  | When                                  | What to show                                                            |
| ----- | ------------------------------------- | ----------------------------------------------------------------------- |
| `200` | Success                               |                                                                         |
| `201` | Comment created                       |                                                                         |
| `204` | Deleted (alarm, comment)              |                                                                         |
| `400` | Invalid body or query parameters      | Field errors, see below                                                 |
| `401` | No token or it has expired            | Log out, redirect to login                                              |
| `403` | No permission                         | Hide the button in advance (2.6); if it still comes, a toast with `detail` |
| `404` | No object **or** it belongs to another tenant | "Alarm not found"                                               |

DRF errors come either as `{"detail": "..."}` or as an object by fields:

```json
{ "ids": ["Ensure this field has no more than 500 elements."] }
```

Rule errors are nested along the structure of the rule's JSON, see
[4.8](#48-how-to-show-validation-errors).

### 2.6. Permissions and element visibility

The server checks **Django permissions**. They are not in the token, so the frontend takes them from its own
user; `user_id` comes from the access token payload:

```http
GET /api/v1/users/user/<user_id>/
```

The response has `roles[]`, each role has `permissions[]` (objects with `codename`) and
`additional_info.ui_permissions` (the project's string UI keys).

Alarms have both:

| UI action                                                        | Django permission (`codename`)                              | UI key                              |
| ---------------------------------------------------------------- | ----------------------------------------------------------- | ----------------------------------- |
| See the "Alarms" section, table, card, comments, counters        | `view_alarm`                                                | `s-gen-alarms`, `s-gen-alarms-read` |
| "Acknowledge" button, bulk acknowledgement                       | `ack_alarm`                                                 | `s-gen-alarms-edit`                 |
| "Clear" button, bulk clearing                                    | `clear_alarm`                                               | `s-gen-alarms-edit`                 |
| "Assign" button                                                  | `assign_alarm`                                              | `s-gen-alarms-edit`                 |
| "Delete alarm" button                                            | `delete_alarm`                                              | `s-gen-alarms-edit`                 |
| Comment input, editing and deleting one's own                    | `change_alarm`                                              | `s-gen-alarms-edit`                 |
| Open the rule builder, preview                                   | `view_alarmrule`                                            | device profile permissions          |
| Create a rule                                                    | `add_alarmrule`                                             | device profile permissions          |
| Change a rule, bulk replacement                                  | `change_alarmrule`                                          | device profile permissions          |
| Delete a rule                                                    | `delete_alarmrule`                                          | device profile permissions          |
| Key catalog (`available-keys`)                                   | `view_deviceprofile`                                        | device profile permissions          |
| "Notifications" screen                                           | `view_notificationsettings` / `change_notificationsettings` | tenant settings                     |

Important details:

- **The server does not check `s-gen-alarms*`**: they are only for hiding elements. Access is decided
  by Django permissions, so hiding a button by the UI key but sending the request without the permission is
  a guaranteed `403`.
- The `TENANT_ADMIN` role gets all alarm permissions from a fixture; a superuser has all permissions and
  sees alarms of **all** tenants in the list, card and counters.
- Only **one's own** comment can be edited and deleted, and only a user one: `SYSTEM` records
  must have no buttons (the server answers `403`).

---

## 3. Alarm screens

The table, live updates, the card and the dashboard tiles are four parts of one
workplace of the person on duty.

### 3.1. Table and filters

Active alarms and the journal are **the same endpoint**, only the `status` filter differs. Make
one screen with a switch, not two.

```http
GET /api/v1/alarms/?status=ACTIVE&severity=CRITICAL&severity=MAJOR&page=1&size=25
```

#### Filters

| Parameter              | Type            | Note                                                                                                                   |
| ---------------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `status`               | string          | `ACTIVE`, `CLEARED`, `UNACK`, `ACK`, `ACTIVE_UNACK`, `ACTIVE_ACK`, `CLEARED_UNACK`, `CLEARED_ACK`. Without it, all     |
| `alarm_type`           | repeatable      | Take the values from `GET alarms/types/`                                                                               |
| `severity`             | repeatable      | `CRITICAL`, `MAJOR`, `MINOR`, `WARNING`, `INDETERMINATE`                                                               |
| `device`               | UUID            | Alarms of the device **and** alarms propagated to it (the gateway's alarm)                                             |
| `room`                 | UUID            | The room the device was in when the alarm was created                                                                  |
| `assignee`             | UUID or `none`  | `none` means unassigned. An empty string does not filter                                                               |
| `date_from`, `date_to` | ISO 8601        | By `start_ts`, bounds inclusive                                                                                        |
| `search_value`         | string          | Substring in the alarm type, device name or room number                                                                |
| `sort_by`              | repeatable      | `start_ts`, `end_ts`, `severity`, `alarm_type`, with `-` for descending. Default `-start_ts`                           |
| `page`, `size`         | numbers         |                                                                                                                        |

The `ACTIVE`/`CLEARED` statuses look only at `cleared`, `UNACK`/`ACK` only at `acknowledged`,
the compound ones at both flags. So "active unacknowledged" is `ACTIVE_UNACK`, not two
parameters.

#### Response

```json
{
  "count": 1,
  "results": [
    {
      "id": "0b3e6a52-4d7e-4f0e-9a51-2d5b8a0f3c11",
      "alarm_type": "Gateway Offline",
      "severity": "CRITICAL",
      "status": "ACTIVE_UNACK",
      "acknowledged": false,
      "cleared": false,
      "start_ts": "2026-09-14T10:18:00.412305Z",
      "end_ts": "2026-09-14T10:41:30.108214Z",
      "ack_ts": null,
      "clear_ts": null,
      "duration_ms": 1409695,
      "details": {
        "message": "Gateway GW-3 is offline",
        "values": { "active": false, "is_gateway": true }
      },
      "tenant": "28c81921-f78e-4864-87d2-cec674f19d1c",
      "originator": "5e6f7a8b-9c0d-4e1f-a2b3-c4d5e6f7a8b9",
      "originator_name": "GW-3",
      "room": null,
      "room_number": null,
      "assignee": null,
      "assign_ts": null,
      "propagate_entity_ids": ["1b2c3d4e-5f60-4718-8293-a4b5c6d7e8f9"],
      "notifications": [],
      "created_at": 1789381080412
    }
  ]
}
```

#### What to show in the columns

| Column       | Field             | How                                                    |
| ------------ | ----------------- | ------------------------------------------------------ |
| Time         | `start_ts`        | For active ones also "lasts N" from `duration_ms`      |
| Severity     | `severity`        | Color and icon, see the table below                    |
| Type         | `alarm_type`      |                                                        |
| Message      | `details.message` | Can be `null`, then show `alarm_type`                  |
| Device       | `originator_name` | A link by `originator`                                 |
| Room         | `room_number`     | Can be `null` (a device without a room)                |
| Status       | `status`          | Four values, see below                                 |
| Assignee     | `assignee`        | An object `{id, email}` or `null`                      |
| Duration     | `duration_ms`     | Final for cleared alarms, "so far" for active ones     |

`duration_ms` is computed by the server: `clear_ts − start_ts` for cleared alarms,
`end_ts − start_ts` for active ones. For an active alarm `end_ts` is the time of the last evaluator pass on
which the condition still held, so the "duration" has grown up to the last check, not up to
"now". If you need a live counter, count from `start_ts` to the current time yourself.

Severity and statuses:

| Severity        | Weight | Suggested color | Icon in Telegram |
| --------------- | --- | ----------------- | ----------------- |
| `CRITICAL`      | 1   | red               | 🔴                |
| `MAJOR`         | 2   | orange            | 🟠                |
| `MINOR`         | 3   | yellow            | 🟡                |
| `WARNING`       | 4   | blue              | 🔵                |
| `INDETERMINATE` | 5   | grey              | ⚪                |

| `status`        | Meaning                             | UI hint                         |
| --------------- | ----------------------------------- | ------------------------------- |
| `ACTIVE_UNACK`  | Active, nobody has reacted          | Highlight, this is the main state |
| `ACTIVE_ACK`    | Active, but acknowledged            | "In progress"                   |
| `CLEARED_UNACK` | Over, but nobody acknowledged it    | Happens: the alarm cleared itself |
| `CLEARED_ACK`   | Over and acknowledged               | A regular journal row           |

#### Sorting by severity: on the client only

`sort_by=severity` sorts **alphabetically**: `CRITICAL`, `INDETERMINATE`, `MAJOR`, `MINOR`,
`WARNING`. This is not the order of importance. If you need sorting by importance, fetch the page and
sort by the weight from the table above:

```ts
const WEIGHT = {
  CRITICAL: 1,
  MAJOR: 2,
  MINOR: 3,
  WARNING: 4,
  INDETERMINATE: 5,
} as const;
rows.sort((a, b) => WEIGHT[a.severity] - WEIGHT[b.severity]);
```

Or do not offer sorting by this column at all and give a severity filter instead: it works
on the server and does not break with pagination.

#### Type list for the filter

```http
GET /api/v1/alarms/types/
```

```json
{ "results": ["Device Offline", "Gateway Offline", "High Temperature"] }
```

These are the types that **have already occurred** for the tenant, not the types from the profile rules. On a fresh
installation the list is empty; in that case hide the type filter or leave free input.
Types contain spaces and must be encoded in the query string (`URLSearchParams` does it by itself).

#### Empty states

| Situation                      | What to show                                                                                                                                 |
| ------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `count: 0` with `status=ACTIVE` | "No active alarms": this is good news, not an error                                                                                         |
| `count: 0` with filters        | "Nothing found" + a button to reset the filters                                                                                              |
| `types/` and the journal are empty | "There have been no alarms yet". If the tenant has no rules, add a hint with a link to the rule builder: without rules alarms never appear |

### 3.2. Live updates (WebSocket)

The alarm table does not need polling: there is an `alarms` stream in the shared v2 demultiplexer.

#### Connection

```ts
const socket = new WebSocket(
  `wss://${apiHost}/api/ws/v2/?token=${accessToken}`,
);
```

The token is passed **in the query string**, a browser WebSocket has no access to headers. With an invalid or
expired token the server closes the connection with code **4001**: it is a signal to refresh the token and
reconnect, not to retry the connection in a loop.

#### Subscription

Each message is addressed to a stream:

```json
{
  "stream": "alarms",
  "payload": {
    "action": "list_subscribe",
    "request_id": 42,
    "query_params": {
      "status": "ACTIVE_UNACK",
      "severity": ["CRITICAL", "MAJOR"],
      "page": 1,
      "size": 50
    }
  }
}
```

- `request_id` is any identifier of yours, it comes back in every reply to this subscription;
- `query_params` are the same filters as in REST, but **lists are passed as arrays**
  (`"severity": ["MAJOR"]`, a string causes a validation error);
- if `status` is not sent, the stream returns **only active ones**; for the journal set it explicitly;
- `action: "list"` is the same but once, without a subscription;
- `action: "list_unsubscribe"` with the same `request_id` unsubscribes.

#### Reply

```jsonc
{
  "stream": "alarms",
  "payload": {
    "errors": [],
    "data": { "count": 3, "results": [/* the same alarm objects */] },
    "action": "list_subscribe",
    "response_status": 200,
    "request_id": 42
  }
}
```

It comes right after the subscription and then on every change: the server sends **the whole page**
again, with your filters and `request_id`. There are no separate "alarm created/changed" events:
replace the whole list.

An error in `query_params` comes the same way, but with `response_status: 400` and a filled `errors`.

#### When an update comes and when it does not

| Comes                                                                            | Does not come                                    |
| -------------------------------------------------------------------------------- | ------------------------------------------------ |
| An alarm is created                                                              | A shift of `end_ts` on the next evaluator pass   |
| Severity is escalated                                                            | An update of `details.message` without a state change |
| An alarm is cleared (by itself or manually)                                      | A new comment                                    |
| `ack`, `clear`, `assign`, deletion, bulk actions: anyone's, including yours      |                                                  |

Two consequences: the "duration" in the table does not tick by itself (3.1), and comments in
an open card have to be requested again after your actions.

#### One subscription per connection

`list_unsubscribe` removes the connection from the tenant's group entirely, so updates stop coming
to **all** `alarms` subscriptions of this socket. Therefore:

- keep one `alarms` subscription per connection;
- when the filters change, do `list_unsubscribe` → `list_subscribe` with the new `query_params`;
- do not subscribe to the same stream again from another component, move the subscription to a store.

#### Client skeleton

```ts
type AlarmPage = { count: number; results: Alarm[] };

const REQUEST_ID = 1;

export function subscribeAlarms(
  socket: WebSocket,
  filters: AlarmFilters,
  onPage: (page: AlarmPage) => void,
) {
  const send = (action: string, extra: object = {}) =>
    socket.send(
      JSON.stringify({
        stream: "alarms",
        payload: { action, request_id: REQUEST_ID, ...extra },
      }),
    );

  socket.addEventListener("message", (event) => {
    const frame = JSON.parse(event.data);
    if (frame.stream !== "alarms" || frame.payload?.request_id !== REQUEST_ID)
      return;

    if (frame.payload.response_status >= 400) {
      console.error("alarms stream error", frame.payload.errors);
      return;
    }
    onPage(frame.payload.data);
  });

  send("list_subscribe", { query_params: filters });
  return () => send("list_unsubscribe");
}
```

After a reconnect the subscription has to be made again: the server remembers nothing about the previous connection.
It is better to fetch the page once over REST for the time of the break, so as not to show stale data.

#### UUIDs come without dashes over WebSocket

A quirk of all v2 streams: the foreign keys `tenant`, `originator`, `room` are serialized as
32 hex characters **without dashes** (`"28c81921f78e486487d2cec674f19d1c"`), while `id`,
`assignee.id` and `propagate_entity_ids` have the usual form with dashes. In REST all UUIDs have dashes.

If you compare ids (for example, "is this an alarm of the open device?"), normalize them:

```ts
const sameId = (a: string, b: string) =>
  a.replace(/-/g, "") === b.replace(/-/g, "");
```

### 3.3. Card and actions

```http
GET /api/v1/alarms/<id>/
```

Returns the same object as in the list. An alarm of another tenant or a wrong id gives `404`.

#### Actions

| Button           | Request                    | Body                        | What changes                                                                           |
| ---------------- | -------------------------- | --------------------------- | -------------------------------------------------------------------------------------- |
| Acknowledge      | `POST alarms/<id>/ack/`    | —                           | `acknowledged: true`, `ack_ts`, a `SYSTEM` comment. A repeated call does nothing       |
| Clear            | `POST alarms/<id>/clear/`  | —                           | `cleared: true`, `clear_ts`, a `SYSTEM` comment "Cleared manually"                     |
| Assign           | `POST alarms/<id>/assign/` | `{"assignee": "<user_id>"}` | `assignee`, `assign_ts`                                                                |
| Unassign         | `POST alarms/<id>/assign/` | `{"assignee": null}`        | `assignee: null`, `assign_ts: null`                                                    |
| Delete           | `DELETE alarms/<id>/`      | —                           | `204`, the alarm and its comments disappear forever                                    |

All except deletion return the updated alarm object: update the card from the response.

Details for the UI:

- **Clear manually only after the cause is removed.** If the rule's condition still
  holds, the evaluator creates a new alarm within the next ~30 seconds. The same goes for deletion.
  It makes sense to show a confirmation with this warning.
- **The assignee** must be an active user of the same tenant, otherwise `404`. Take the list for the
  dropdown from `GET /api/v1/users/users/`.
- **Deletion** erases the incident from the journal. For the history "Clear" is the right choice.
- Acknowledgement and clearing are independent axes: a cleared alarm can be acknowledged, and vice versa.

#### Comments

```http
GET /api/v1/alarms/<id>/comments/
```

An array **without pagination**, newest first:

```json
[
  {
    "id": "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f",
    "alarm_comment_type": "OTHER",
    "comment": { "text": "Technician is on the way, ETA 15 minutes" },
    "user": {
      "id": "5b8f0c0e-7d8f-4a55-9d4e-0f2f6d1f7a10",
      "email": "engineer@hotel.uz"
    },
    "created_at": 1789381332000
  },
  {
    "id": "8f9a0b1c-2d3e-4f5a-9b6c-7d8e9f0a1b2c",
    "alarm_comment_type": "SYSTEM",
    "comment": { "subtype": "ACKNOWLEDGED", "text": "Alarm acknowledged" },
    "user": {
      "id": "5b8f0c0e-7d8f-4a55-9d4e-0f2f6d1f7a10",
      "email": "engineer@hotel.uz"
    },
    "created_at": 1789381212551
  }
]
```

Create: `POST alarms/<id>/comments/` with `{"text": "..."}` (up to 4000 characters), response `201`.
Edit: `PUT alarms/<id>/comments/<comment_id>/` with the same body, delete: `DELETE`, `204`.

**The two types of records are rendered differently.** `OTHER` is a person's message. `SYSTEM` is a system
record of a lifecycle event; it cannot be edited or deleted (the server answers `403`), and it is better
shown as an event in a timeline than as a message:

| `comment.subtype`  | Extra fields        | What to show                                                                    |
| ------------------ | ------------------- | ------------------------------------------------------------------------------- |
| `SEVERITY_CHANGED` | `from`, `to`        | "Severity raised: MINOR → MAJOR"                                                |
| `ACKNOWLEDGED`     | —                   | "Acknowledged, <email>"                                                         |
| `CLEARED`          | —                   | "Cleared" (the text `Alarm cleared` means automatically, `Cleared manually` manually) |
| `ASSIGNED`         | `assignee`          | "Assigned to <email>"                                                           |
| `UNASSIGNED`       | `assignee: null`    | "Unassigned"                                                                    |

`SYSTEM` records of the evaluator have `user` equal to `null`: the server did it, not a person.

After an edit your own `OTHER` comment gets `edited: true` and `edited_at` in `comment`,
handy for an "edited" label.

Edit errors:

| Response                                                 | Reason                           |
| -------------------------------------------------------- | -------------------------------- |
| `403 {"detail": "System comments are read-only."}`       | You are trying to edit a `SYSTEM` one |
| `403 {"detail": "You can only edit your own comments."}` | Another user's comment           |

#### Bulk actions

```http
POST /api/v1/alarms/bulk/ack/
Content-Type: application/json

{"ids": ["0b3e6a52-4d7e-4f0e-9a51-2d5b8a0f3c11", "7d9e0f1a-2b3c-4d5e-8f60-718293a4b5c6"]}
```

```json
{ "updated": 1, "requested": 2 }
```

From 1 to 500 ids per call (more than 500 `ids` → `400`). `updated` is how many rows actually changed:
already acknowledged ones (for `bulk/ack/`), already cleared ones (for `bulk/clear/`), missing ids and those of other tenants
are silently skipped. Show the difference honestly: "Acknowledged 1 of 2, the rest were already
acknowledged".

### 3.4. Counters for the dashboard

```http
GET /api/v1/alarms/summary/?date_from=2026-09-01T00:00:00Z&date_to=2026-09-14T23:59:59Z
```

```json
{
  "total": 12,
  "active": 5,
  "unacknowledged": 3,
  "by_severity": { "MAJOR": 7, "CRITICAL": 3, "MINOR": 2 },
  "by_type": {
    "Device Offline": 7,
    "Gateway Offline": 3,
    "High Temperature": 2
  }
}
```

- the parameters are `date_from`, `date_to` (by `start_ts`) and `status`; without them, for all time;
- `active` is the uncleared ones in the same selection, `unacknowledged` the uncleared and unacknowledged ones;
- `by_severity` and `by_type` are sorted by descending count, severities are **not** in the order of
  importance: sort by weight yourself;
- a severity or type without alarms is missing from the keys: when drawing a legend of five severities, substitute
  `0` for the missing ones.

The "Active alarms" tile on the dashboard is updated by the same WS stream: subscribe with
`{"status": "ACTIVE", "size": 1}` and use `count` from `data` without fetching the rows.

---

## 4. Rule builder

Rules have their own CRUD: a rule is a separate entity with an FK to a device profile, it applies to all
active devices of this profile. The conditions inside a rule use the ThingsBoard format, with fields in
**camelCase**, unlike the envelope (`device_profile`, `enabled`) and the rest of the API, where
snake_case.

The semantics (what `DURATION` is, how the schedule is computed, in what order severities are tried)
are in [`alarms.md` §4–5](alarms.md#4-rule-format). Here is what to show in the form.

### 4.1. Where the rules are

Each rule has its own row and its own address, the profile does not have to be saved again.

```http
GET /api/v1/alarms/rules/?device_profile=<profile_id>
```

```json
{
  "count": 1,
  "results": [
    {
      "id": "4f1c9a0b-62d7-4f1e-9b3a-5c8d7e6f0a12",
      "device_profile": "7c1e2a8e-3b0f-4a8e-9f0d-51b7e0c7a4d2",
      "device_profile_name": "Thermostats",
      "enabled": true,
      "alarmType": "High Temperature",
      "createRules": {"MINOR": {"condition": {"condition": [], "spec": {"type": "SIMPLE"}}}},
      "clearRule": null,
      "propagate": false,
      "propagateRelationTypes": [],
      "propagateToOwner": false,
      "propagateToTenant": false,
      "created_at": 1789381080412,
      "updated_at": 1789381080412
    }
  ]
}
```

The rule body is a ThingsBoard object (camelCase) plus the GRMS envelope (snake_case):
`device_profile`, `enabled`, and in responses `id`, `device_profile_name`, `created_at`, `updated_at`.
The mix of cases is intentional: a recipe from the documentation or an export from TB goes into the body
without changes.

List filters: `device_profile`, `alarm_type` (repeatable), `enabled`, `search_value`,
`sort_by` (`alarm_type`, `created_at`, with `-`), `page`, `size` (default 50).

A new tenant has no rules at all: the list is empty until the user creates them. Profiles to
choose from: `GET /api/v1/main/device-profile/`.

### 4.2. Creating, changing, deleting

```http
POST /api/v1/alarms/rules/            → 201, the created rule
PUT  /api/v1/alarms/rules/<id>/       → 200, the changed rule
DELETE /api/v1/alarms/rules/<id>/     → 204
```

What matters for the form:

1. **`PUT` is partial.** Send only what changed. To turn a rule off: `{"enabled": false}`,
   no need to send the conditions again.
2. **`device_profile` is required on creation** and defines the tenant of the rule: a `tenant` field in the body
   is not accepted.
3. **`alarmType` is unique within the profile.** A second rule of the same type on the same profile is a `400`
   with an error in `alarmType`. On another profile the same type is allowed.
4. **The response is normalized.** The server fills in the defaults (`spec: {"type": "SIMPLE"}`,
   `ignoreCase: false`, `inherit: false`, `timezone: "UTC"`, `propagate*: false`), so
   reload the form from the response, otherwise the next save goes with "your" version of the rule.
5. **Deletion does not touch the journal.** Alarms raised by this rule stay, but nobody
   clears them automatically any more, so offer to clear them with `bulk/clear/`.

```ts
const created = await api.post("alarms/rules/", { device_profile: profileId, ...rule });
await api.put(`alarms/rules/${created.id}/`, { enabled: false });
await api.delete(`alarms/rules/${created.id}/`);
```

**Saving the whole editor at once**: `POST /api/v1/alarms/rules/bulk/`:

```json
{"device_profile": "7c1e2a8e-3b0f-4a8e-9f0d-51b7e0c7a4d2", "alarms": [{"alarmType": "Device Offline", "createRules": {}}]}
```

Matching is by `alarmType`: a rule from the array updates the existing one of the same type (the id and
history are kept), new types are created, **those missing from the array are deleted**. An empty array
clears all rules of the profile. The `200` response is the final list of the profile's rules.

This is also the import path: the `alarms` array has exactly the format exported by a ThingsBoard
profile.

The evaluator picks up the changes on its next pass, within 30 seconds, no
extra steps are needed.

### 4.3. Key catalog

The key field in a condition is not free input: a typo gives a rule that never fires,
and there is no error at all. So keys are chosen from the catalog:

```http
GET /api/v1/alarms/available-keys/?search_value=temp
```

```json
{
  "timeseries": ["AC Setpoint", "Room Temperature"],
  "attributes": [
    "active",
    "gatewayActive",
    "lastActivityTime",
    "notifyOnOffline"
  ],
  "entity_fields": [
    "name",
    "type",
    "label",
    "status",
    "is_active",
    "is_gateway",
    "room.number",
    "room.floor",
    "room.state"
  ]
}
```

- `timeseries`: telemetry keys that the tenant's devices have actually sent → `key.type: "TIME_SERIES"`;
- `attributes`: server attributes of devices → `key.type: "ATTRIBUTE"`;
- `entity_fields`: a fixed whitelist of fields of the device and its room → `key.type: "ENTITY_FIELD"`;
- `search_value` filters the first two lists (substring, case-insensitive);
- the response is **cached for 5 minutes**: a key that has just appeared shows up in the catalog with a delay.
  It is worth allowing manual input as a fallback, but with a warning.

### 4.4. Rule structure and form fields

One rule (`DeviceProfileAlarm`) is one "card" in the editor:

| JSON field                                                                     | Control                                                                      | Required         |
| ------------------------------------------------------------------------------ | ---------------------------------------------------------------------------- | ---------------- |
| `alarmType` | Text, up to 255 characters. Unique within the profile | yes |
| `id` | Read-only: the rule UUID. Ignored in the request body | — |
| `createRules`                                                                  | An object `severity → rule`. In the UI, tabs or a list of blocks by severity | yes, at least one |
| `clearRule`                                                                    | The same block, but without `alarmDetails`                                   | no               |
| `propagate`, `propagateRelationTypes`, `propagateToOwner`, `propagateToTenant` | Checkboxes + a list of relation types | no |
| `device_profile` | Profile selector | yes on creation |
| `enabled` | "Rule enabled" switch | no, default `true` |

The block of one severity (`AlarmRule`):

| JSON field            | Control                                                             |
| --------------------- | ------------------------------------------------------------------- |
| `condition.condition` | A list of filters (AND between them), at least one                  |
| `condition.spec`      | Selector "fire at once / holds for a time N / N checks in a row"    |
| `schedule`            | Selector "always / window / by day"                                 |
| `alarmDetails`        | Text of the message template with substitutions                     |
| `dashboardId`         | Not used, do not show it                                            |

The whole tree:

```text
rule (alarmType)
├── createRules
│   └── CRITICAL | MAJOR | MINOR | WARNING | INDETERMINATE
│       ├── condition
│       │   ├── condition[]        ← filters, combined with AND
│       │   │   ├── key {type, key}
│       │   │   ├── valueType
│       │   │   ├── value          ← only for key.type = CONSTANT
│       │   │   └── predicate      ← NUMERIC | BOOLEAN | STRING | COMPLEX
│       │   └── spec               ← SIMPLE | DURATION | REPEATING
│       ├── schedule               ← ANY_TIME | SPECIFIC_TIME | CUSTOM
│       └── alarmDetails
├── clearRule                      ← the same structure
└── propagate*
```

### 4.5. Filter editor

A filter is a "key value" + a "condition on it":

```json
{
  "key": { "type": "TIME_SERIES", "key": "Room Temperature" },
  "valueType": "NUMERIC",
  "predicate": {
    "type": "NUMERIC",
    "operation": "GREATER",
    "value": { "defaultValue": 30 }
  }
}
```

**Step 1: the key.** A source selector (`TIME_SERIES`, `ATTRIBUTE`, `ENTITY_FIELD`, `CONSTANT`) and
a name selector from the catalog. `CONSTANT` needs no name, but the `value` field with a literal is required.

**Step 2: the value type (`valueType`).** It defines both how the server reads the value and
which predicate is allowed. The link is strict, the validator checks it:

| `valueType` | Allowed `predicate.type`     | When to choose                                   |
| ----------- | ---------------------------- | ------------------------------------------------ |
| `NUMERIC`   | `NUMERIC`                    | Numbers: temperature, setpoint, humidity         |
| `BOOLEAN`   | `BOOLEAN`                    | Flags: `active`, `notifyOnOffline`, `is_gateway` |
| `STRING`    | `STRING`                     | Text: name, room number, firmware version        |
| `DATE_TIME` | `NUMERIC`                    | Timestamps (Unix ms), compared as numbers        |

A hint for the form: when `valueType` changes, reset the whole `predicate`: the types have different
operations.

**Step 3: the predicate.** Operations by type:

| Type      | Operations                                                                                   | Extra                                                                                       |
| --------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `NUMERIC` | `EQUAL`, `NOT_EQUAL`, `GREATER`, `LESS`, `GREATER_OR_EQUAL`, `LESS_OR_EQUAL`                 |                                                                                             |
| `BOOLEAN` | `EQUAL`, `NOT_EQUAL`                                                                         | The value is a `true`/`false` switch                                                        |
| `STRING`  | `EQUAL`, `NOT_EQUAL`, `STARTS_WITH`, `ENDS_WITH`, `CONTAINS`, `NOT_CONTAINS`, `IN`, `NOT_IN` | An `ignoreCase` checkbox; for `IN`/`NOT_IN` a list of values (an array or a comma-separated string) |
| `COMPLEX` | `AND`, `OR` over nested predicates                                                           | Nesting depth **at most 5**                                                                 |

`COMPLEX` means "several conditions on **the same** key": a range, a set of exceptions.
Conditions on different keys are different filters in the list (they are combined with AND anyway). OR
between different keys cannot be expressed in this format, two separate rules are needed.

```json
{
  "type": "COMPLEX",
  "operation": "OR",
  "predicates": [
    { "type": "NUMERIC", "operation": "LESS", "value": { "defaultValue": 30 } },
    {
      "type": "NUMERIC",
      "operation": "GREATER",
      "value": { "defaultValue": 70 }
    }
  ]
}
```

**Step 4: the threshold value.** It is not just a number but an object:

```json
{
  "defaultValue": 30,
  "dynamicValue": {
    "sourceType": "CURRENT_ROOM",
    "sourceAttribute": "temperatureMax",
    "inherit": true
  }
}
```

| Field          | Control                                                                                            |
| -------------- | -------------------------------------------------------------------------------------------------- |
| `defaultValue` | A value by type: number / switch / text / list                                                     |
| `dynamicValue` | An optional "take from an attribute" block: source selector + attribute name + "look higher" checkbox |

Sources: `CURRENT_DEVICE` (a server attribute of the device), `CURRENT_ROOM`
(`additional_info.attributes` of the room), `CURRENT_TENANT` (the same for the tenant). `inherit: true`:
if there is no attribute, look higher along the chain `device → room → tenant`; if it is found nowhere,
`defaultValue` is used.

At least one of the two is needed: both `defaultValue` and `dynamicValue` empty is a `400`. In the UI this
reads as "Threshold" + an optional checkbox "Override on the room/tenant".

### 4.6. Spec editor

| `spec.type` | Fields                                                                 | UI text                               |
| ----------- | ---------------------------------------------------------------------- | ------------------------------------- |
| `SIMPLE`    | —                                                                      | "Fire at once"                        |
| `DURATION`  | `unit`: `SECONDS`/`MINUTES`/`HOURS`/`DAYS`, `predicate`: a value > 0   | "The condition holds continuously for N minutes" |
| `REPEATING` | `predicate`: an integer ≥ 1                                            | "The condition is met N checks in a row" |

```jsonc
{"type": "DURATION", "unit": "MINUTES", "predicate": {"defaultValue": 10}}
{"type": "REPEATING", "predicate": {"defaultValue": 3}}
```

`predicate` here is the same value object as for the threshold, so the duration can also be taken
from an attribute. In a simple form `defaultValue` is enough.

What is important to explain to the user right in the form:

- checks run about every 30 seconds, so `REPEATING 3` ≈ "a minute in a row", not "three messages
  from the device";
- one failed check resets both the `DURATION` timer and the `REPEATING` counter: the condition must
  hold **continuously**;
- the spec works for `clearRule` too: "clear only if everything has been fine for N minutes".

### 4.7. Schedule editor

| `schedule.type` | Fields                                                          |
| --------------- | --------------------------------------------------------------- |
| `ANY_TIME`      | — (the same as no `schedule`)                                   |
| `SPECIFIC_TIME` | `timezone`, `daysOfWeek: number[]`, `startsOn`, `endsOn`        |
| `CUSTOM`        | `timezone`, `items[]`: `{enabled, dayOfWeek, startsOn, endsOn}` |

```json
{
  "type": "SPECIFIC_TIME",
  "timezone": "Asia/Tashkent",
  "daysOfWeek": [1, 2, 3, 4, 5],
  "startsOn": 32400000,
  "endsOn": 64800000
}
```

Rules that are easy to forget:

- days of the week are **ISO**: Monday `1` … Sunday `7`;
- `startsOn`/`endsOn` are **milliseconds from midnight** in the given time zone, range `0…86400000`;
- `timezone` is an IANA name (`Asia/Tashkent`); an unknown value → `400`. The default is `UTC`,
  but it is better to fill in the hotel's zone explicitly;
- `startsOn == endsOn` is the whole day;
- `startsOn > endsOn` is a window across midnight (`23:00 → 07:00`). The day of the week is checked against
  the **current** day, so for "every night" list all seven days;
- in `CUSTOM`, a day that is missing from `items` or has `enabled: false` means the rule is off all that day.

Time conversion:

```ts
const toMs = (hours: number, minutes = 0) => (hours * 60 + minutes) * 60_000;
const fromMs = (ms: number) => ({
  hours: Math.floor(ms / 3_600_000),
  minutes: (ms % 3_600_000) / 60_000,
});
// 09:00 → 32400000, 18:00 → 64800000, 23:00 → 82800000, 24:00 → 86400000
```

A warning for the UI: outside the schedule the rule is not just "silent", it loses the accumulated
`DURATION` count. A 09:00–18:00 window with a duration of 15 minutes does not fire on an incident that began at 08:55.

### 4.8. How to show validation errors

The server returns `400` that repeats **the structure of the rule's JSON**, so the error can be highlighted
right in the form field. For a single rule (`POST`/`PUT`) the path starts with the field:

```json
{
  "createRules": {
    "MAJOR": {
      "condition": {
        "condition": [
          {},
          {
            "predicate": [
              "valueType NUMERIC needs NUMERIC predicates, got ['BOOLEAN']."
            ]
          }
        ],
        "spec": {
          "predicate": ["A DURATION needs a positive 'defaultValue'."]
        }
      }
    }
  }
}
```

It reads: block `MAJOR`, the filter with index `1`, field `predicate`. An empty object `{}` is
a valid array element, the indexes are kept.

In `rules/bulk/` and `rules/preview/` the same is wrapped in `alarms` with the rule index:

```json
{"alarms": [{}, {"createRules": ["This dictionary may not be empty."]}]}
```

Frequent messages:

| Text                                                           | What is wrong                             |
| -------------------------------------------------------------- | ----------------------------------------- |
| `valueType NUMERIC needs NUMERIC predicates, got ['BOOLEAN'].` | `valueType` and `predicate.type` do not match |
| `A DURATION needs a positive 'defaultValue'.`                  | The duration is `0` or negative           |
| `A REPEATING count must be an integer of at least 1.`          | A fractional or zero number of repeats    |
| `Either 'defaultValue' or 'dynamicValue' is required.`         | An empty threshold                        |
| `This dictionary may not be empty.`                            | `createRules` without any severity        |
| `Duplicate alarmType: ['High Temperature'].`                   | Two rules of one type in the profile      |
| `ENTITY_FIELD must be one of [...]`                            | A field outside the whitelist             |
| `A CONSTANT key needs a 'value'.`                              | `CONSTANT` has no literal                 |
| `Nested COMPLEX predicates may not go deeper than 5.`          | Nesting is too deep                       |
| `Unknown timezone 'Asia/Tashkent2'.`                           | A typo in the time zone                   |
| `A COMPLEX predicate needs at least one child.`                | Empty `predicates`                        |

### 4.9. Preview: a required step before saving

A bad rule opens an alarm on every device of the profile and sends them all to Telegram. So
run the rules against the current data before saving:

```http
POST /api/v1/alarms/rules/preview/
Content-Type: application/json

{"device_profile": "<profile_id>", "alarms": [/* rules from the form, not saved yet */]}
```

Without `alarms` the **enabled** rules of the profile are run, that is "what would fire now".

```jsonc
{
  "device_count": 42,
  "alarms": [
    {
      "alarmType": "High Temperature",
      "create_rules": [
        {
          "severity": "MINOR",
          "spec": "DURATION",
          "matched_count": 2,
          "sample": [
            {
              "id": "9a4d7c2e-1f3b-4c5d-8e6f-7a8b9c0d1e2f",
              "name": "Thermostat 305",
              "room": "305",
              "message": "Temperature 27.6° in room 305"
            },
            {
              "id": "1b2c3d4e-5f60-4718-8293-a4b5c6d7e8f9",
              "name": "Thermostat 412",
              "room": "412",
              "message": "Temperature 28.1° in room 412"
            }
          ]
        }
      ],
      "clear_rule": { "matched_count": 38, "sample": [/* ... */] }
    }
  ]
}
```

How to show it:

- `matched_count` out of `device_count`: "2 of 42 devices match the condition now";
- `sample`: up to five examples with the message already rendered, so the user sees what
  the alarm will look like;
- `matched_count` close to `device_count` is a **red flag**: almost certainly the operation or the
  scale of the threshold is mixed up. It is worth a warning and a confirmation;
- `spec` and `schedule` are **ignored** in the preview: it answers "does the condition hold
  now", not "will it fire in 10 minutes". Say so in a label, otherwise `matched_count: 2` with
  `DURATION` looks like "2 alarms will appear now";
- `clear_rule` is `null` if there is no clear rule;
- invalid rules get a `400` with the same error structure (4.8), so the preview also works as
  a "Check" button.

The preview writes nothing to the database.

### 4.10. The `alarmDetails` message template

A string with `${...}` substitutions, the result goes to `details.message` of the alarm and to Telegram.
Available:

| Substitution                       | Value                                                                                             |
| ---------------------------------- | ------------------------------------------------------------------------------------------------- |
| `${originatorName}`                | Device name                                                                                       |
| `${room}`                          | Room number or an empty string                                                                    |
| `${alarmType}`, `${alarmSeverity}` | Type and severity                                                                                 |
| `${<key>}`                         | The value of a telemetry key, attribute or field: `${Room Temperature}`, `${active}`, `${room.floor}` |

Spaces in key names are allowed. An unrecognized substitution stays in the text as is:
it is not an error, but it looks bad, so let the editor insert keys from the catalog instead of
typing them.

Only keys **used in the conditions** of this rule or of other rules of the profile are guaranteed
to be substituted. An empty template gives `"<alarmType> — <device name>"`.

### 4.11. Propagation

| Field                    | UI checkbox                                     | What it does                                                                                |
| ------------------------ | ----------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `propagate`              | "Show on related devices"                       | The alarm is visible in the cards of devices related to the source (for example, devices behind a gateway) |
| `propagateRelationTypes` | A list of relation types, empty by default = any | Narrows the relations                                                                      |
| `propagateToOwner`       | "Attach to the room"                            | Adds the room id                                                                            |
| `propagateToTenant`      | "Attach to the tenant"                          | Adds the tenant id                                                                          |

The result is visible in `propagate_entity_ids` of the alarm and in the `?device=<id>` filter, which also
returns propagated alarms. It is computed **once, when the alarm is created**: relations added
later do not extend an old alarm.

### 4.12. Client-side validation before sending

To avoid a `400`, check in the form:

- `alarmType` is not empty and is unique among the profile's rules;
- `createRules` has at least one severity;
- every condition has at least one filter;
- `predicate.type` matches `valueType` (the table in 4.5), including everything nested in `COMPLEX`;
- a value has a `defaultValue` or a `dynamicValue` with a non-empty `sourceAttribute`;
- `DURATION`: `unit` is chosen, the value > 0; `REPEATING`: an integer ≥ 1;
- a `CONSTANT` key has `value` filled in, the others have `key.key`;
- schedule: days are chosen, the time is in the range `0…86400000`, the time zone is from the IANA list;
- the depth of `COMPLEX` ≤ 5;
- `COMPLEX` is not empty.

### 4.13. Templates: where to get a ready rule

An empty builder is a bad starting point: building a working connectivity rule from scratch without reading
the documentation is almost impossible. So there is a catalog of ready rules.

```http
GET /api/v1/alarms/rule-templates/
```

```json
{
  "results": [
    {
      "id": "high-temperature",
      "name": "High temperature",
      "description": "Temperature above 30° for more than 5 minutes. The threshold can be overridden per room with the \"temperatureMax\" attribute.",
      "requires": {"attributes": [], "timeseries": ["Room Temperature"]},
      "rule": {"alarmType": "High Temperature", "createRules": {"MINOR": {}}, "clearRule": {}}
    }
  ]
}
```

There are four now: `device-offline`, `gateway-offline`, `high-temperature`, `low-temperature`.
The first two are a pair of connectivity rules with the right filters, which otherwise would have to be built by hand.

**UI scenario**

1. The "Add a typical rule" button → a list from `results` (`name` + `description`);
2. a choice → `rule` goes into the builder form as is;
3. the user edits the threshold or duration;
4. a regular `POST /api/v1/alarms/rules/` with `device_profile` added.

The `requires` field has the keys the template depends on. The frontend already fetches
[`available-keys`](#43-key-catalog): compare the lists and mark the template as not applicable if
the tenant does not send the needed telemetry. A rule on a missing key silently never fires,
which is the nastiest way to "break" monitoring.

```ts
function isApplicable(template: AlarmRuleTemplate, keys: AvailableKeys): boolean {
  return (
    template.requires.timeseries.every((key) => keys.timeseries.includes(key)) &&
    template.requires.attributes.every((key) => keys.attributes.includes(key))
  );
}
```

Templates create nothing by themselves: until the user chooses a template and saves the rule, the
tenant has no rules. A full analysis of each template and a dozen more recipes for specific tasks are
in [`alarms.md` §6](alarms.md#6-connectivity-rules-devices-and-gateways) and
[§7](alarms.md#7-recipes).

## 5. Notification settings and the device toggle

Two small screens without which there is nowhere to send alarms.

### 5.1. Notification settings of the tenant

The "Settings → Notifications" screen. The resource is single, without an id: always the settings of the current tenant.

```http
GET /api/v1/main/notification-settings/
```

```json
{
  "tenant_id": "28c81921-f78e-4864-87d2-cec674f19d1c",
  "notify_delay_sec": 300,
  "min_severity": "MINOR",
  "channels": {
    "telegram": {"enabled": true, "chat_id": "-1002345678901", "last_error": null},
    "whatsapp": {"enabled": true, "recipients": ["998901234567"], "last_error": null, "daily_limit": 50, "sent_today": 3},
    "email": {"enabled": true, "recipients": ["ops@hotel.uz", "engineer@hotel.uz"], "last_error": null}
  }
}
```

`PUT` is **partial**, you can send only the changed fields, including inside a channel block:
the blocks are merged by key, other channels are not affected:

```http
PUT /api/v1/main/notification-settings/
Content-Type: application/json

{"min_severity": "MAJOR", "channels": {"telegram": {"enabled": true, "chat_id": "-1002345678901"}}}
```

| Field                         | Control               | Range     | Label for the user                                                                     |
| ----------------------------- | --------------------- | --------- | -------------------------------------------------------------------------------------- |
| `notify_delay_sec`            | Number                | `0…86400` | "Do not report alarms that cleared faster than in N seconds". Default 300              |
| `min_severity`                | Severity selector     |           | "Report this severity and above"                                                       |
| `channels.telegram.enabled`   | Switch                |           | "Send alarms to Telegram"                                                              |
| `channels.telegram.chat_id`   | Text, up to 64 characters |       | "Chat or group id". Negative for groups, starts with `-100` for supergroups            |
| `channels.whatsapp.enabled`   | Switch                |           | "Send alarms to WhatsApp"                                                              |
| `channels.whatsapp.recipients`| List of phones (tags) | up to 20  | "Technical managers' numbers". Input with `+`, spaces and dashes; the server stores digits only (`998901234567`) and removes duplicates |
| `channels.whatsapp.daily_limit` | Read-only           |           | How many messages a day the hotel has. Only a roomio superadmin can change it          |
| `channels.whatsapp.sent_today` | Read-only            |           | How many have been sent today (in the hotel's time zone). Show as "12 of 50 today"     |
| `channels.email.enabled`      | Switch                |           | "Send alarms by email"                                                                 |
| `channels.email.recipients`   | List of emails (tags) | up to 20  | "Recipients". The server lowercases the addresses and removes duplicates               |
| `channels.<channel>.last_error` | Read-only           |           | Text of the channel's last permanent error                                             |

It is convenient to draw a card for each key of `channels`: `enabled` and
`last_error` are common to all, the other fields belong to each channel. New channels may appear later;
an unknown key can simply be left out.

How to show it:

- A non-empty `last_error` of a channel is a warning in its card. Telegram: "Telegram rejected
  the message: `<text>`" (the bot was not added to the group, was removed from it, wrong chat id). Email:
  "The mail server rejected all addresses: `<text>`". WhatsApp: "WhatsApp did not deliver to the numbers:
  `<text>`" (the number is not registered in WhatsApp or not added to the test list). The field is reset to `null` on any
  save of this channel's block, so after a fix the warning disappears by itself.
- A wrong address gives a `400` with an error by element index:
  `{"channels": {"email": {"recipients": {"1": ["Enter a valid email address."]}}}}`. A wrong
  phone in WhatsApp gives a `400` with a list: `{"channels": {"whatsapp": {"recipients": ["'12345' is not a phone number in international format"]}}}`.
- WhatsApp is sent **from the shared roomio number**, the hotel only lists the recipients. If the number is
  not configured on the server, the switch gives a `400`
  `{"channels": {"whatsapp": {"enabled": ["WhatsApp is not available on this installation"]}}}`.
- The hotel has a daily message limit (`daily_limit`, one message = one summary to one number).
  Above the limit alarms **do not come to WhatsApp at all**, not even the next day; Telegram and email
  work as usual. When `sent_today >= daily_limit`, it is worth showing a warning:
  "The WhatsApp limit for today is used up, new alarms will come only to Telegram and email".
  In the journal such alarms have a `whatsapp:<number>` line with `skipped: true` in `notifications`.
- WhatsApp gets a short summary (how many new and cleared alarms plus the most serious one), not
  the full list as in Telegram and email. Every message is paid, so it is worth a hint in the
  interface not to duplicate numbers with other channels without need.
- The channels are independent: both can be on, the delay and `min_severity` are shared.
- The delay is easiest to explain like this: the alarm appears in the journal at once, and in Telegram after
  `notify_delay_sec`; if it clears earlier, there is no message at all.
- The bot token is set on the server in environment variables and is not visible through the API. If it is not set,
  notifications do not go out, and it looks like "enabled, but nothing comes";
  the bot setup instructions for the admin are in [`alarms.md` §10.1](alarms.md#101-setup).

### 5.2. The toggle in the device card

The device serializer has a boolean field `notify_on_offline`: a wrapper over the server
attribute `notifyOnOffline`, which the "device offline" rule relies on.

```http
GET /api/v1/main/device/<device_id>/     →  {"...": "...", "notify_on_offline": true}
```

It is written in the regular device body:

```http
PUT /api/v1/main/device/<device_id>/
Content-Type: application/json

{"...": "all device fields from GET", "notify_on_offline": false}
```

- The device `PUT` is also **full**: send the object received from `GET` with the field changed.
- The field is optional: if it is not sent, the attribute does not change.
- Devices created before the toggle appeared may have no attribute; in this case the API
  returns `true`.
- When a device is created, the default is `true`.

The label must explain the effect honestly: **a toggle that is off disables not only the notifications but
also the alarms themselves** of this device by the connectivity rule: they will not be in the journal either. The toggle affects
custom rules only if they filter by `notifyOnOffline` themselves.

The field also comes in the device list, no separate request per device is needed.

---

## 6. TypeScript types

A block ready to copy: it describes everything that comes and goes.

```ts
/* ------------------------------- Alarms -------------------------------- */

export type AlarmSeverity =
  "CRITICAL" | "MAJOR" | "MINOR" | "WARNING" | "INDETERMINATE";
export type AlarmStatus =
  "ACTIVE_UNACK" | "ACTIVE_ACK" | "CLEARED_UNACK" | "CLEARED_ACK";

export interface UserRef {
  id: string;
  email: string;
}

export interface AlarmDetails {
  message?: string;
  /** Values of the keys from the condition at the moment it last fired. */
  values?: Record<string, unknown>;
}

export interface AlarmNotification {
  /** Delivery target: "telegram", "email", or "whatsapp:<number>" — one row per WhatsApp recipient. */
  channel: "telegram" | "email" | `whatsapp:${string}` | string;
  raised_at: string;
  cleared_at: string | null;
  /** Not sent: the tenant's daily WhatsApp limit was reached. Show as "skipped (limit)", not as sent. */
  skipped: boolean;
}

export interface Alarm {
  id: string;
  alarm_type: string;
  severity: AlarmSeverity;
  status: AlarmStatus;
  acknowledged: boolean;
  cleared: boolean;
  /** ISO 8601, UTC. */
  start_ts: string;
  end_ts: string;
  ack_ts: string | null;
  clear_ts: string | null;
  duration_ms: number;
  details: AlarmDetails | null;
  tenant: string;
  originator: string;
  originator_name: string;
  room: string | null;
  room_number: string | null;
  assignee: UserRef | null;
  assign_ts: string | null;
  propagate_entity_ids: string[];
  /** Channels that have already reported the alarm (or skipped it, `skipped`); a channel missing from the list has not. */
  notifications: AlarmNotification[];
  /** Unix time in milliseconds, unlike the other dates. */
  created_at: number;
}

export interface Page<T> {
  count: number;
  results: T[];
}

export type AlarmStatusFilter =
  AlarmStatus | "ACTIVE" | "CLEARED" | "UNACK" | "ACK";

export type AlarmSortField =
  | "start_ts"
  | "-start_ts"
  | "end_ts"
  | "-end_ts"
  | "severity"
  | "-severity"
  | "alarm_type"
  | "-alarm_type";

export interface AlarmFilters {
  status?: AlarmStatusFilter;
  alarm_type?: string[];
  severity?: AlarmSeverity[];
  device?: string;
  room?: string;
  /** User id, or "none" for unassigned ones. */
  assignee?: string;
  date_from?: string;
  date_to?: string;
  search_value?: string;
  sort_by?: AlarmSortField[];
  page?: number;
  size?: number;
}

export interface AlarmSummary {
  total: number;
  active: number;
  unacknowledged: number;
  by_severity: Partial<Record<AlarmSeverity, number>>;
  by_type: Record<string, number>;
}

/* ------------------------------ Comments ------------------------------- */

export type AlarmCommentType = "OTHER" | "SYSTEM";
export type AlarmCommentSubtype =
  "SEVERITY_CHANGED" | "ACKNOWLEDGED" | "CLEARED" | "ASSIGNED" | "UNASSIGNED";

export interface AlarmComment {
  id: string;
  alarm_comment_type: AlarmCommentType;
  comment: {
    text?: string;
    subtype?: AlarmCommentSubtype;
    from?: AlarmSeverity;
    to?: AlarmSeverity;
    assignee?: string | null;
    edited?: boolean;
    edited_at?: string;
  };
  /** null: the record was made by the evaluator, not a person. */
  user: UserRef | null;
  created_at: number;
}

/* ---------------------- Rules (ThingsBoard format) --------------------- */

export type ConditionKeyType =
  "TIME_SERIES" | "ATTRIBUTE" | "ENTITY_FIELD" | "CONSTANT";
export type ValueType = "NUMERIC" | "BOOLEAN" | "STRING" | "DATE_TIME";
export type TimeUnit = "SECONDS" | "MINUTES" | "HOURS" | "DAYS";
export type DynamicValueSource =
  "CURRENT_DEVICE" | "CURRENT_ROOM" | "CURRENT_TENANT";

export interface DynamicValue {
  sourceType: DynamicValueSource;
  sourceAttribute: string;
  /** Look higher along the chain device → room → tenant. */
  inherit?: boolean;
}

export interface PredicateValue<T> {
  defaultValue?: T | null;
  dynamicValue?: DynamicValue | null;
}

export type NumericOperation =
  | "EQUAL"
  | "NOT_EQUAL"
  | "GREATER"
  | "LESS"
  | "GREATER_OR_EQUAL"
  | "LESS_OR_EQUAL";
export type BooleanOperation = "EQUAL" | "NOT_EQUAL";
export type StringOperation =
  | "EQUAL"
  | "NOT_EQUAL"
  | "STARTS_WITH"
  | "ENDS_WITH"
  | "CONTAINS"
  | "NOT_CONTAINS"
  | "IN"
  | "NOT_IN";

export interface NumericPredicate {
  type: "NUMERIC";
  operation: NumericOperation;
  value: PredicateValue<number>;
}

export interface BooleanPredicate {
  type: "BOOLEAN";
  operation: BooleanOperation;
  value: PredicateValue<boolean>;
}

export interface StringPredicate {
  type: "STRING";
  operation: StringOperation;
  /** For IN/NOT_IN, an array or a comma-separated string. */
  value: PredicateValue<string | string[]>;
  ignoreCase?: boolean;
}

export interface ComplexPredicate {
  type: "COMPLEX";
  operation: "AND" | "OR";
  /** All children compare the value of the same key. Depth ≤ 5. */
  predicates: KeyFilterPredicate[];
}

export type KeyFilterPredicate =
  NumericPredicate | BooleanPredicate | StringPredicate | ComplexPredicate;

export type AlarmConditionSpec =
  | { type: "SIMPLE" }
  | { type: "DURATION"; unit: TimeUnit; predicate: PredicateValue<number> }
  | { type: "REPEATING"; predicate: PredicateValue<number> };

export interface CustomScheduleItem {
  enabled: boolean;
  /** ISO: 1 = Monday. */
  dayOfWeek: number;
  /** Milliseconds from midnight, 0…86400000. */
  startsOn: number;
  endsOn: number;
}

export type AlarmSchedule =
  | { type: "ANY_TIME" }
  | {
      type: "SPECIFIC_TIME";
      timezone?: string;
      daysOfWeek: number[];
      startsOn: number;
      endsOn: number;
    }
  | { type: "CUSTOM"; timezone?: string; items: CustomScheduleItem[] };

export interface ConditionFilter {
  key: { type: ConditionKeyType; key?: string };
  valueType: ValueType;
  /** A literal, only for key.type = "CONSTANT". */
  value?: unknown;
  predicate: KeyFilterPredicate;
}

export interface AlarmRule {
  condition: {
    /** Filters are combined with AND, at least one. */
    condition: ConditionFilter[];
    spec?: AlarmConditionSpec;
  };
  schedule?: AlarmSchedule | null;
  alarmDetails?: string | null;
}

/** The rule entity: the GRMS envelope + a ThingsBoard object in one body. */
export interface AlarmRule extends DeviceProfileAlarm {
  /** Only in responses. */
  id: string;
  device_profile: string;
  device_profile_name?: string;
  enabled: boolean;
  created_at?: number;
  updated_at?: number;
}

export interface AlarmRuleFilters {
  device_profile?: string;
  alarm_type?: string[];
  enabled?: boolean;
  search_value?: string;
  sort_by?: Array<"alarm_type" | "-alarm_type" | "created_at" | "-created_at">;
  page?: number;
  size?: number;
}

/** An entry of the GET /alarms/rule-templates/ catalog. */
export interface AlarmRuleTemplate {
  id: string;
  name: string;
  description: string;
  /** Keys the template reads: compare with available-keys. */
  requires: { attributes: string[]; timeseries: string[] };
  /** A ready rule: add device_profile and send it to POST /alarms/rules/. */
  rule: DeviceProfileAlarm;
}

/** The rules/bulk/ body: the same array a ThingsBoard profile exports. */
export interface AlarmRuleBulkPayload {
  device_profile: string;
  alarms: DeviceProfileAlarm[];
}

export interface DeviceProfileAlarm {
  id?: string;
  alarmType: string;
  createRules: Partial<Record<AlarmSeverity, AlarmRule>>;
  clearRule?: AlarmRule | null;
  propagate?: boolean;
  propagateRelationTypes?: string[];
  propagateToOwner?: boolean;
  propagateToTenant?: boolean;
}

/* ---------------------- Key catalog and preview ------------------------ */

export interface AvailableKeys {
  timeseries: string[];
  attributes: string[];
  entity_fields: string[];
}

export interface PreviewMatch {
  matched_count: number;
  sample: Array<{
    id: string;
    name: string;
    room: string | null;
    message: string;
  }>;
}

export interface PreviewResult {
  device_count: number;
  alarms: Array<{
    alarmType: string;
    create_rules: Array<
      {
        severity: AlarmSeverity;
        spec: AlarmConditionSpec["type"];
      } & PreviewMatch
    >;
    clear_rule: PreviewMatch | null;
  }>;
}

/* ----------------------------- Settings ------------------------------- */

export interface NotificationSettings {
  tenant_id: string;
  notify_delay_sec: number;
  min_severity: AlarmSeverity;
  channels: {
    telegram: TelegramChannelSettings;
    whatsapp: WhatsAppChannelSettings;
    email: EmailChannelSettings;
  };
}

export interface ChannelSettings {
  enabled: boolean;
  /** Read-only. */
  last_error: string | null;
}

export interface TelegramChannelSettings extends ChannelSettings {
  chat_id: string;
}

export interface WhatsAppChannelSettings extends ChannelSettings {
  /** E.164 digits without "+", e.g. "998901234567". */
  recipients: string[];
  /** Read only. Messages per day the hotel may send from roomio's number. */
  daily_limit: number;
  /** Read only. Messages sent today, in the hotel's time zone. */
  sent_today: number;
}

export interface EmailChannelSettings extends ChannelSettings {
  recipients: string[];
}

/* ---------------------------- WebSocket -------------------------------- */

export interface WsRequest {
  stream: "alarms";
  payload: {
    action: "list" | "list_subscribe" | "list_unsubscribe";
    request_id: number | string;
    query_params?: AlarmFilters;
  };
}

export interface WsResponse {
  stream: "alarms";
  payload: {
    errors: unknown[];
    /** Note: tenant / originator / room come without dashes. */
    data: Page<Alarm> | null;
    action: string | null;
    response_status: number;
    request_id: number | string | null;
  };
}
```

---

## 7. Pitfalls and acceptance checklist

A short digest: where it is easiest to make a mistake and what to check before handing over.

### 7.1. Pitfalls

| What                                                                            | Why it matters                                                                 |
| ------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| The device `PUT` is **full**, not partial | Send the object from `GET` with the field changed. For rules (`alarms/rules/<id>/`) `PUT` is, on the contrary, partial |
| `rules/bulk/` **deletes** rules missing from the array | Change a single rule with `POST`/`PUT`/`DELETE`; use `bulk` only when you send the whole set |
| `sort_by=severity` sorts alphabetically                                         | Sort by importance on the client (3.1)                                         |
| In WebSocket `tenant`, `originator`, `room` are UUIDs **without dashes**        | Compare ids normalized (3.2)                                                   |
| `list_unsubscribe` turns off all subscriptions to the stream on this socket     | Keep one subscription per connection (3.2)                                     |
| WS is silent on a shift of `end_ts` and on new comments                         | "Duration" does not tick by itself; request comments again (3.2)               |
| `created_at` is a number (Unix ms), the other dates are ISO strings             | Do not pass them to `new Date()` alike without looking                         |
| `+` in filter dates has to be encoded as `%2B`                                  | Use `URLSearchParams`, do not join strings                                     |
| Another tenant's alarm gives `404`, not `403`                                   | The message is "not found", not "no access"                                    |
| `available-keys` is cached for 5 minutes                                        | A key that has just appeared is not visible in the catalog at once             |
| `alarms/types/` returns only types that **have occurred**                       | On a fresh installation the list is empty                                      |
| `assignee=none` is the "unassigned" filter, not the absence of a filter         | Do not send an empty string                                                    |
| `alarmType` is unique within a profile (it may repeat on different profiles) | A second rule of the same type is a `400` in the `alarmType` field |
| A disabled rule (`enabled: false`) neither creates nor **clears** alarms | After it is disabled, active alarms can only be cleared manually |
| `preview` ignores `spec` and `schedule` | Label it "the condition holds now", not "an alarm will appear" |
| Manual clearing or deletion while the condition holds → a new alarm in ~30 s    | Warn in the confirmation dialog                                                |
| `bulk/*` accepts at most 500 ids, `updated` can be less than `requested`        | Show the actual result                                                         |
| Severity is only escalated upwards                                              | There is no "lowering", do not draw it in the history                          |
| `notify_on_offline: false` disables both alarms and notifications of the device | The label must explain this                                                    |
| A new tenant has no rules at all                                                | Until rules are created there are no alarms: add a hint on the empty screen    |
| `ack` is idempotent, `assign` writes a `SYSTEM` record on every call            | Do not call `assign` on every keystroke in the user search                     |
| `details.message` can be `null`                                                 | Fall back to `alarm_type`                                                      |
| `room_number` can be `null`                                                     | A device can be without a room                                                 |

### 7.2. Acceptance checklist

**Alarm table**

- [ ] the "Active / Journal" switch changes `status`, not the endpoint;
- [ ] filters by type, severity, room, device, assignee, period and search go to the server;
- [ ] pagination is computed from `count`;
- [ ] sorting by severity does not look broken (done on the client or absent);
- [ ] there is one WS subscription, reconnecting after `4001` refreshes the token;
- [ ] empty states tell "no alarms" from "nothing found".

**Card**

- [ ] `ack` / `clear` / `assign` update the card from the response;
- [ ] buttons are hidden without the corresponding permission;
- [ ] `SYSTEM` comments are shown as events and without edit buttons;
- [ ] other people's and system comments have no buttons, one's own can be edited and deleted;
- [ ] clearing and deletion ask for confirmation and warn that the alarm may reappear.

**Rule builder**

- [ ] there is an "Add a typical rule" button from `rule-templates/`, templates that do not apply are marked by `requires`;
- [ ] keys are chosen from `available-keys`, free input is marked as risky;
- [ ] `valueType` is strictly linked to the predicate type, the predicate is reset on a change;
- [ ] thresholds support `dynamicValue` with a choice of source and `inherit`;
- [ ] schedule time is entered as hours:minutes and goes to the API in milliseconds from midnight;
- [ ] days of the week are ISO, Monday first;
- [ ] `preview` is called before saving, the result is shown to the person;
- [ ] `400` errors are highlighted in the form fields by the path from the response;
- [ ] a single rule is saved with the rule's `POST`/`PUT`, not with a bulk replacement;
- [ ] the form is reloaded from the `PUT` response.

**Settings and device**

- [ ] `last_error` of each channel is shown as a warning;
- [ ] `notify_delay_sec` is explained in words, not only as a number;
- [ ] the `notify_on_offline` toggle is saved with the full device body.
