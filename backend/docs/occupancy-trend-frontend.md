# Occupancy trend widget

Share of rooms people slept in, per day: overall and by room type. Occupancy comes from the `Occupancy State`
tag, which the controller derives from a presence sensor and the door contact. It is presence, not check-in:
a paid room that is empty at night counts as free.

The socket is shared: `wss://<api-host>/api/ws/v2/?token=<access>`, stream `occupancy_trend`. The hotel is taken
from the token.

## Subscription

```json
{
  "stream": "occupancy_trend",
  "payload": {
    "action": "list_subscribe",
    "request_id": "occupancy-1",
    "query_params": { "period": "14d", "timezone": "Europe/Athens" }
  }
}
```

- Each widget has its own `request_id`. When the parameters change, send `list_subscribe` with the same `request_id`.
- When the widget is closed, send `list_unsubscribe` with the same `request_id`.

### Parameters (`query_params`)

All of them are optional.

| Field | Default | Description |
|---|---|---|
| `period` | `"14d"` | the last `7d`, `14d` or `30d` of finished nights |
| `date_from`, `date_to` | `null` | custom dates instead of `period`, at most 90 days; without `date_to`, up to the last finished night |
| `room_types` | `[]` | room type ids |
| `rooms` | `[]` | room ids. Cannot be combined with `room_types` |
| `excluded_rooms` | `[]` | ids of rooms to leave out |
| `timezone` | the server's `TIME_ZONE` | the hotel's time zone, used to split the days |

## Response

Sent right away and then every minute. Each message is complete: replace the data as a whole.

```json
{
  "date_from": "2026-09-25",
  "date_to": "2026-10-08",
  "current": { "percent": 41.1, "amount": 81, "total": 200, "no_data": 3 },
  "points": [
    { "date": "2026-09-25", "percent": 78.2, "amount": 154, "total": 200, "no_data": 3 }
  ],
  "room_types": [
    {
      "id": "0b6c…",
      "title": "Deluxe",
      "current": { "percent": 44.0, "amount": 22, "total": 50, "no_data": 0 },
      "points": [{ "date": "2026-09-25", "percent": 80.0, "amount": 40, "total": 50, "no_data": 0 }]
    }
  ]
}
```

- The Percent / Amount switch needs no new request: `percent` and `amount` come together.
- `percent` = `amount` / (`total` − `no_data`).
- `percent` and `amount` are `null` when the state of every room is unknown. Draw a gap, not a zero.
- Rooms without a type come as the last group, with `id: null` and `title: null`.
- Errors: `response_status: 400` means invalid parameters and no subscription; `500` means the calculation failed,
  the server retries in a minute.

## How it is calculated

- A day's point is the night from that date to the next one, 22:00 to 06:00 in the hotel's time zone. A room is
  occupied if people were inside for at least an hour in total during the night.
- An unfinished night is not in `points`: today's point appears tomorrow after 06:00.
- `current` is the number of rooms with people inside right now. During the day it is usually lower than at night,
  so do not connect it to the chart line.
- A tag value holds until the next one arrives. A room silent for more than 30 days goes to `no_data`.
- If several devices of a room send the tag, the room is occupied when at least one of them says so.
- Rooms, their types and devices are the current ones: deleted rooms disappear from past days too.
