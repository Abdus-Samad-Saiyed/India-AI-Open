# Order lifecycle and dispatch

Tomato uses one Django app and PostgreSQL for concurrent writes. SQLite supports the local demo. Django views check the JWT and resource ownership before calling the order and dispatch functions.

## Order transitions

| From | To | Who can do it | Effect |
| --- | --- | --- | --- |
| New | `PLACED` | Customer | Save the order under a customer-scoped idempotency key. |
| `PLACED` | `ACCEPTED` | Owning restaurant | Require a recorded payment that matched the total. |
| `ACCEPTED` | `READY` | Owning restaurant | Save a due dispatch job in the transaction that changes the status. |
| `READY` | `PICKED_UP` | Assigned rider | Record that the rider collected the order. |
| `PICKED_UP` | `DELIVERED` | Assigned rider | Release the rider's slot. |
| `PLACED` | `CANCELLED` | Owning customer, owning restaurant, or admin | Close the order and retain any payment record. |
| `ACCEPTED` | `CANCELLED` | Owning restaurant or admin | Close the order and retain its payment record. |
| `READY` | `CANCELLED` | Admin | Remove pending work, cancel the pending offer, and release an occupied slot. |

`DELIVERED` and `CANCELLED` are terminal. A verified payment sets `paid_at` and leaves the current order status in place. The database rejects an unpaid order in a paid-only status. The payment provider's unique event ID prevents duplicate application.

## Rider locations and offers

Each rider has one latest-location row. Pings update that row with a database timestamp. If the latest ping is at least 60 seconds old, the worker treats the rider as offline. Indexed latitude and last-seen fields narrow the candidate set, and a Haversine distance selects the nearest eligible rider within 5 km.

A due job is keyed by its order. The separate `run_dispatch` process reads due jobs, locks the order, and issues a 30-second offer. Pending offers use space when selecting candidates. The rider's active assignments decide whether acceptance fits their capacity. The worker skips locked orders on PostgreSQL and rechecks the capacity of the chosen rider under the rider's lock.

If an offer expires, it is marked expired and another eligible rider can receive it. The worker skips riders offered the same order in the last minute. With no candidate, the job waits five seconds. Accepting an offer checks the deadline under the order and rider locks, records acceptance, and removes the job. A conditional database constraint permits one pending or accepted offer per order. The accepted offer is the assignment, and releasing it keeps the record for history.

## Tracking and support

Tracking reads committed order and rider data. The ETA uses straight-line distance, a 1.25 route factor, 18 km/h, and a two-minute pickup allowance before collection. The estimate updates from new rider coordinates and becomes unavailable when the assigned rider's location is stale.

Support binds all tool reads to the order that passed the ownership check. The model can choose the status or delay tool. The Python functions classify the current delay and format the answer directly from saved values.

[Implementation](../api/models.py) · [Order rules](../api/orders.py) · [Dispatch tests](../api/test_dispatch.py) · [API contract](CONTRACT.md)
