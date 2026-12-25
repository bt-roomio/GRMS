# AC efficiency widget

Shows how far the room temperature is from the one the guests ask for.
The data comes over WebSocket: a month of a large hotel takes seconds to calculate, so the chart arrives
in parts and fills from right to left, from recent days to older ones.

The socket is shared: `wss://<api-host>/api/ws/v2/?token=<access>`, stream `ac_efficiency`. The hotel is taken from the token.

## Subscription

```json
{
  "stream": "ac_efficiency",
  "payload": {
    "action": "list_subscribe",
    "request_id": "ac-widget-1",
    "query_params": { "period": "30d", "timezone": "Europe/Athens" }
  }
}
```

- Each widget has its own `request_id`, which tells the replies apart.
- When the period or filters change, send `list_subscribe` with the same `request_id`: the previous calculation
  stops even if the new request returns `400`. One message of the old subscription may still arrive, so check `data.period`.
- When the widget is closed, send `list_unsubscribe` with the same `request_id`.

### Parameters (`query_params`)

All of them are optional, `{}` gives the last 24 hours for all rooms.

| Field | Default | Description |
|---|---|---|
| `period` | `"24h"` | `24h`, `7d` or `30d` |
| `room_types` | `[]` | room type ids |
| `rooms` | `[]` | room ids. Cannot be combined with `room_types` |
| `excluded_rooms` | `[]` | ids of rooms to leave out |
| `only_checked_in` | `true` | only the time when a guest was staying in the room |
| `only_ac_on` | `true` | only the time when the AC is on |
| `ac_on_tag` | `"AC ON OFF"` | on/off tag |
| `setpoint_tag` | `"AC Setpoint"` | setpoint tag |
| `room_temp_tag` | `"Room Temperature"` | room temperature tag |
| `outdoor_device`, `outdoor_tag` | `null` | outdoor sensor; can only be set together |
| `timezone` | the server's `TIME_ZONE` | the hotel's time zone (`Europe/Athens`), used to split the days |

If `room_types` and `rooms` are empty, all rooms are used. Deleted rooms and rooms of other hotels are silently skipped.
The widget settings are stored in `Dashboard.configuration`, there is no separate request for them.

## Messages

Every message holds the complete state: replace the data as a whole, do not merge it.

```json
{
  "stream": "ac_efficiency",
  "payload": {
    "action": "list_subscribe",
    "request_id": "ac-widget-1",
    "response_status": 200,
    "errors": [],
    "data": {
      "period": "30d",
      "start": "2026-10-23T21:00:00Z",
      "end": "2026-11-22T21:40:00Z",
      "loading": true,
      "progress": 19,
      "summary": {
        "room_temp": 23.39,
        "setpoint": 26.28,
        "deviation": 5.07,
        "outdoor_temp": null,
        "rooms": 161,
        "hours": 2416.06
      },
      "points": [
        {
          "ts": "2026-11-21T22:00:00Z",
          "room_temp": 23.39,
          "setpoint": 26.28,
          "deviation": 5.07,
          "outdoor_temp": null,
          "rooms": 161,
          "hours": 2416.06
        }
      ]
    }
  }
}
```

Order:

1. Right after the subscription comes whatever is already cached. If the cache is empty, `points` is empty and `progress` is 0.
2. While `loading: true`, new messages keep coming with more and more points. `progress` is a percentage.
   `summary` covers only the loaded points, so it changes until the load ends.
3. `loading: false` means everything is loaded. After that an update comes every minute, without partial results.

Errors: `response_status: 400` means invalid parameters and no subscription. `500` means the calculation failed,
the server retries by itself in a minute.

- Build the time axis from `start` for the whole period: `points` contains only the loaded intervals.
- `points[].ts` is the start of the interval. After the load, `24h` has 24 hourly points, `7d` has 56 points of 3 hours,
  `30d` has 30 calendar days. The last interval is not over yet.
- `null` instead of a temperature means the interval has no suitable data. Draw a gap, not a zero.
- `outdoor_temp` is `null` while the sensor is not configured or is silent.
- `rooms` and `hours` tell how many rooms and room-hours the calculation covers. The `rooms` of the points
  do not add up to `summary.rooms`: one room falls into many intervals.
- `deviation` is the average of |`room_temp` − `setpoint`|. It is not the difference of the two averages: +3° in one
  room and −3° in another give a `deviation` of 3, although the averages are equal.

For the chart: `room_temp` is the "House avg" line, `setpoint` ± 1 is the "Target" band, `outdoor_temp` is "Outdoor".

## How it is calculated

- Averages are weighted by time: a tag value holds until the next one arrives.
- The AC is on only if the tag is `1` or `true`.
- Room temperatures outside 5–50°, setpoints outside 10–35° and outdoor temperatures outside ±60° are ignored.
- A device that has sent none of the three tags for more than 24 hours drops out of the calculation.
- A cancelled booking does not count as a stay: such a record has no check-in or check-out marks.
  A guest who left without a `check_out` date is skipped too: it is not known when they left.
- A stay is taken from the guest's `check_in` and `check_out`. `check_out` is the planned one, so after an early
  departure the guest still counts as staying until then. A guest who has not checked out counts as staying until now.

## Known limitations

- **Guest moves.** The history of moves is not stored, so the whole stay belongs to the new room.
- **Replacing or moving a controller.** Telemetry belongs to the room the device is in now:
  after a device is deleted its past data disappears, after a move it goes to the new room.
- **Switch to winter time.** The `7d` chart may return `500` for about an hour, then it recovers
  by itself.
- **Time zones offset by 30 or 45 minutes** (for example `Asia/Kolkata`). `24h` and `7d` points are shifted by part of
  an hour, and the last one may be empty; for `30d` the day boundaries are shifted by part of an hour.

## Speed

Finished days are cached (`AC_EFFICIENCY_CACHE_TTL`), the current one is recalculated every minute.
Changing rooms, types, period or time zone usually answers at once. Changing the tags or the `only_*` flags starts
the load anew. If several people have the same widget open, the calculation runs once.
If the widget is closed or a filter changes during a load, the started portion is finished and stays in the cache.
A process calculates at most two portions at a time, the rest wait.
