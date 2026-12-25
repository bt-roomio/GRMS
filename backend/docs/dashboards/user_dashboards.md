# User and role dashboards: implementation and API

Oct 29, 2026 · <https://room.io>

## Overview

Previously a dashboard could only be linked to a room type (`RoomType.dashboard` and `RoomType.engineering_dashboard`). Now dashboards are also assigned to people: directly to a user or through their role. Each user sorts their own dashboards, and only they see that order.

| Part | What is done | Status |
| --- | --- | --- |
| Models | M2M `User.dashboards` and `Role.dashboards`, the order table `DashboardPosition`, migration `users/0015` | Done |
| Assignment | The `dashboards` field in the user and role API, a check that the dashboard belongs to the same hotel | Done |
| Admin CRUD | The shared `/main/dashboard/`: all dashboards of the hotel, users and roles can be selected on create and edit | Done |
| "My dashboards" | `/users/me/dashboards/`, saving the order `/users/me/dashboards/order/`, opening `/users/me/dashboard/<id>/` | Done |
| Review | Code review findings are fixed: a race when saving the order, roles and users without a hotel, inactive users | Done |

Commit: `a84f9e39` in `dev`. Later the separate CRUD `/users/dashboards/` was merged into `/main/dashboard/`.

## How it works

- **Assignment to a user**: `User.dashboards`. A user can have any number of dashboards.
- **Assignment to a role**: `Role.dashboards`. All users with this role see its dashboards.
- **Dashboards visible to a user** are the union of their own and those received through roles, without duplicates. A dashboard assigned both directly and through a role is shown once. Only dashboards of the user's current hotel (`tenant`) count.
- **Order (`DashboardPosition`)** is a "user, dashboard, position" record in the `users_dashboard_positions` table. Each user has their own order: two people with the same role sort the same dashboards independently.
- **Dashboards without a position**, for example newly assigned ones, go to the end of the list, by `title`.

When a dashboard or a user is deleted, the links and positions are deleted by cascade. If a dashboard is no longer assigned to a user, its old position is simply not used and disappears the next time the order is saved.

```mermaid
flowchart LR
    U[User] -- "User.dashboards" --> D[Dashboards]
    U -- "roles" --> R[Role]
    R -- "Role.dashboards" --> D
    D --> V["Visible: own ∪ from roles,<br/>own hotel only, no duplicates"]
    P["DashboardPosition<br/>(user, dashboard, position)"] -.-> V
    V --> L["GET /me/dashboards/<br/>by position, then by title"]
```

## Rules and limitations

- The dashboard must belong to the same hotel as the user or role. Otherwise 400 `Dashboard out of scope: <titles>.`
- **A role without a hotel** (global) cannot hold dashboards: 400 `A role without a tenant cannot hold dashboards.`
- **A user without a hotel** (chain admin) cannot hold dashboards: 400 `A user without a tenant cannot hold dashboards.` The "My dashboards" list shows only dashboards of the user's own hotel, so such an assignment would have no effect.
- **Changing a user's hotel** (`tenant` in `PUT users/user/<id>/`): a user can only be moved to a hotel available to the caller (a regular admin: only their own, a chain admin: within the chain), otherwise 400 `Tenant out of scope.`; only a superuser without a chain can leave a user without a hotel. `roles` and `dashboards` are checked against the new hotel. If `dashboards` is not sent, the user's old dashboards and order are reset.
- **Deactivated users** are not shown in the `users` field. Their link is kept on PUT, and after reactivation the dashboards come back.
- A dashboard linked to a room type still cannot be deleted: unlink it from `RoomType` first. This rule is shared by `main` and `users` (`ensure_not_linked_to_room_types`).

## API for the frontend

Paths without a prefix are under `/api/v1/users/`.

### The `dashboards` field of users and roles

Affected endpoints: `users/`, `user/<id>/`, `roles/`, `role/<id>/` and the admin user endpoints that use the same serializer.

- **Write**: a list of ids, `"dashboards": ["<uuid>", ...]`. The field is optional; if it is not sent on PUT, the assignments do not change.
- **Read**: a list of objects in short form:

```json
"dashboards": [
  {
    "id": "01b4ac29-32bd-4c5b-b42f-7a709d1ba68f",
    "title": "Thermostats",
    "assigned_customers": null,
    "mobile_hide": false,
    "mobile_order": null,
    "image": null,
    "external_id": null
  }
]
```

### Admin CRUD: `/api/v1/main/dashboard/`

There is no separate CRUD in `users` any more. The list `GET /api/v1/main/dashboard/` returns all dashboards of the hotel, whether or not they are assigned to anyone. Owners are set in the same request that creates or edits the dashboard.

| Method | Path | Permission |
| --- | --- | --- |
| `GET` | `/api/v1/main/dashboard/` | `main.view_dashboard` |
| `POST` | `/api/v1/main/dashboard/` | `main.add_dashboard` |
| `GET` | `/api/v1/main/dashboard/<id>/` | `main.view_dashboard` |
| `PUT` | `/api/v1/main/dashboard/<id>/` | `main.change_dashboard` |
| `DELETE` | `/api/v1/main/dashboard/<id>/` | `main.delete_dashboard` |

The list parameters have not changed: `page`, `size`, `search_field=title`, `search_value`, `sort_by` (`title`, `-title`, `created_at`, `-created_at`). The response is `{"count": ..., "results": [...]}`.

The `POST`/`PUT` body has the fields of a regular dashboard plus optional owners:

```json
{
  "title": "Reception board",
  "configuration": {},
  "user_ids": ["b5c0a9db-6082-402a-86c0-25e8f24ab19e"],
  "role_ids": ["4131460f-05d5-4597-aba5-53f34fbfc66e"]
}
```

- `user_ids` and `role_ids` **replace** the whole list of owners: whoever is not in the list loses the dashboard. If a field is not sent, the owners of that type do not change.
- There may be no owners: `[]` removes the dashboard from all users or roles.
- Users and roles must belong to the caller's hotel, otherwise 400 `User out of scope` / `Role out of scope`.
- A title repeated within the hotel becomes `<title> Copy N`.

In the response (list, detail, `POST`, `PUT`) the owners come like this:

```json
"users": [{"id": "b5c0a9db-...", "email": "test@gmail.com"}],
"roles": [{"id": "4131460f-...", "name": "SYS_ADMIN"}]
```

### "My dashboards"

No separate permissions are needed, being authenticated is enough.

| Method | Path | What it does |
| --- | --- | --- |
| `GET` | `me/dashboards/` | Dashboards visible to the current user in their order (short form, no pagination) |
| `PUT` | `me/dashboards/order/` | Saves a new order and returns the list already sorted by it |
| `GET` | `me/dashboard/<id>/` | The full dashboard (with `configuration`), without `users`/`roles`; 404 if it is assigned to the user neither directly nor through a role |

The `PUT` body is the full list of ids in the desired order, as after drag-and-drop:

```json
{"ids": ["01b4ac29-32bd-4c5b-b42f-7a709d1ba68f", "e91dd3e9-d109-4924-b82d-95262d4ceece"]}
```

- The list replaces the previous order entirely. Dashboards missing from it go to the end, by `title`.
- Repeated ids: 400 `Dashboard ids must be unique.`
- An id that is not among those visible to the user: 400 `Dashboard not available: <id>.`
- An empty list `{"ids": []}` resets the order: everything is sorted by `title`.
- Parallel saves by one user (a double click, two tabs) run one after another, the response of the last one is the final order.

## UI recommendations

- **User and role cards**: a "Dashboards" multiselect with the dashboards of the hotel; send `dashboards` as a list of ids. For a global role and a chain admin it is better to hide the field: the backend returns 400 anyway.
- **"My dashboards" screen**: the list from `GET me/dashboards/` with dragging; after a drop, send the whole list to `PUT me/dashboards/order/` and draw the order from the response.
- **Dashboards screen** (`/main/dashboard/`): add "Users" and "Roles" columns, and two multiselects to the create and edit form. When editing, send complete `user_ids`/`role_ids`, not only the changes.
- **Opening a dashboard**: from the "My dashboards" screen take the full dashboard from `GET me/dashboard/<id>/`: the `main.view_dashboard` permission is not needed. Admin screens still use `/api/v1/main/dashboard/<id>/`.

## Where the code is

| What | File |
| --- | --- |
| Models | `apps/users/models.py` (`User.dashboards`, `Role.dashboards`, `DashboardPosition`) |
| Migration | `apps/users/migrations/0015_role_dashboards_user_dashboards_dashboardposition_and_more.py` |
| Serializer with owners | `apps/main/serializers/dashboard.py` (`DashboardSerializer`) |
| Order serializer | `apps/users/serializers/dashboard.py` |
| The `dashboards` field | `apps/users/serializers/user.py`, `apps/users/serializers/role.py` |
| Endpoints | `apps/main/views/dashboard.py`; "My dashboards": `apps/users/views/dashboards.py`, `apps/users/urls.py` |
| Deletion guard | `apps/main/views/dashboard.py` (`ensure_not_linked_to_room_types`) |
| Tests | `apps/main/tests/test_dashboard.py`, `apps/users/tests/test_dashboards.py` |
