# Guest status

The `status` field comes wherever a guest is returned: `/api/v1/main/guest/` and the `guests` stream. Read-only.

| `status` | Meaning | `is_active` | `is_reservation` |
|---|---|---|---|
| `reserved` | a booking, the guest has not arrived yet | `true` | `true` |
| `checked_in` | staying | `true` | `false` |
| `checked_out` | has left | `false` | `false` |
| `cancelled` | a booking closed before check-in: cancellation or no-show | `false` | `true` |

- The database computes the status from two flags. The flags are still what you change: `is_reservation: false` is
  a check-in, `is_active: false` is a check-out, or a cancellation for a booking.
- With `is_active: false` the `is_reservation` you send is ignored: a booking always becomes `cancelled`.
- Guest lists return active guests only, so `checked_out` and `cancelled` are visible in the response to the change
  itself and in the `subscribe` event of the `guests` stream.
- Mews guests have one record per customer: it is reused for a new booking, and the status refers to
  the latest stay.

## Old records

Before the field existed, a cancellation from the PMS reset `is_reservation`, so such bookings get `checked_out`.
They can only be told apart by empty `check_in_source` and `check_out_source`, and only since October 2026:
before that these marks were not always set.
