# Django models and order lifecycle

Proposed for review on 23 December 2026. The current API still serves fixtures. The evaluator's routes and specified payloads remain the boundary for the implementation. [API contract](CONTRACT.md)

The first migration implements only `User`, `Restaurant`, and `Order`. The creation function compares the restaurant and total stored on the order for a repeat key. These two inputs are fixed after creation in this slice. The fuller model below describes later work, including location fields, status history, and a request fingerprint if the creation payload needs one. [Current implementation](../api/orders.py)

The second migration adds payment events and `paid_at`. The order functions record an already verified event and allow the owning restaurant to accept a paid `PLACED` order. The webhook's signature and freshness checks will run before calling the recording function. [Payment and acceptance tests](../api/test_orders.py)

The third migration adds the dispatch job, keyed by its order. Marking an accepted order ready saves one immediately due job. Worker polling, job completion, and status history are still planned. [Ready transition](../api/orders.py)

## Data model

Use one Django app and PostgreSQL for persisted orders. Keep the HTTP views together and move only the database operations that need transactions into service functions. Start with the custom user model in the first migration so role and ownership references have a stable target. Give API-facing resources UUIDs and serialize them as strings. [Django custom user models](https://docs.djangoproject.com/en/5.2/topics/auth/customizing/#substituting-a-custom-user-model)

| Django model | Fields and relationships | Constraints and indexes |
| --- | --- | --- |
| `User` | Extend `AbstractUser` with a UUID and one role using `TextChoices`. Roles are `CUSTOMER`, `RESTAURANT`, `RIDER`, and `ADMIN`. | Each restaurant or rider account owns one profile in this iteration. The API admin role is separate from Django admin-site permissions. |
| `Restaurant` | One-to-one account, pickup latitude and longitude. | Validate coordinate ranges. |
| `Rider` | One-to-one account, capacity. | Capacity must be at least one. Capacity is fixed at actor creation in the first implementation. |
| `RiderLocation` | One-to-one rider, latest latitude, longitude, and server receipt time `seen_at`. | One row per rider. Index `seen_at`. Upsert the latest ping and ignore writes with older server receipt times. A rider is offline once the last ping is at least 60 seconds old. |
| `Order` | Customer account, restaurant, status, decimal total, `paid_at`, pickup and drop-off coordinates, idempotency key, normalized request fingerprint, creation and update timestamps. | Unique customer and key. Check nonnegative total, valid status values, and that `ACCEPTED`, `READY`, `PICKED_UP`, and `DELIVERED` have a `paid_at` value. Snapshot the pickup coordinates when creating the order. |
| `OrderStatusChange` | Order, acting account, previous status, next status, timestamp. The initial event has an empty previous status. | Append one row with each committed transition. Index order and change ID for stable history. |
| `PaymentEvent` | Unique provider event ID, order, amount, receipt time, and outcome. | Record valid matching events including those arriving after cancellation. Match event amount to the stored order total before applying it. |
| `DispatchJob` | One-to-one order, `run_after`, and nullable `finished_at`. | Index `run_after` for unfinished jobs. The worker polls the table for due jobs. |
| `Offer` | Order, rider, status, `offered_at`, `expires_at`, nullable `accepted_at`, and nullable `released_at`. States are `PENDING`, `ACCEPTED`, `EXPIRED`, and `CANCELLED`. The accepted row is the assignment. | Conditional unique constraint on order across `PENDING` and `ACCEPTED` offers. Keep accepted offers in that status after release to preserve one assignment per order. Index pending offers by rider and expiry, and active assignments by rider. |

Use `CheckConstraint` for row-local invariants and `UniqueConstraint` for conditional uniqueness. A check on the order row alone cannot verify who acted, which status preceded the write, or how many active assignments a rider has. Those rules belong in the transactional services. Reference orders, offers, and actor records with protected foreign keys where deleting a parent would erase operational history. [Django model constraints](https://docs.djangoproject.com/en/5.2/ref/models/constraints/)

Evaluator IDs resolve to the customer account, restaurant profile, or rider profile. The signed token identifies the account. Services resolve the profile and check that it owns the resource for that route. The actor response keeps the existing `id`, `token`, and rider `capacity` fields.

## Order state machine

```mermaid
stateDiagram-v2
    [*] --> PLACED
    PLACED --> ACCEPTED
    ACCEPTED --> READY
    READY --> PICKED_UP
    PICKED_UP --> DELIVERED
    PLACED --> CANCELLED
    ACCEPTED --> CANCELLED
    READY --> CANCELLED
```

The main path and payment gate come from the brief. Role permissions, cancellation windows, and response codes below are proposals.

| Transition | Actor | Guard and atomic effects |
| --- | --- | --- |
| Create → `PLACED` | Customer | Validate the request, save the order and initial history entry, and scope the idempotency key to the caller. |
| `PLACED` → `ACCEPTED` | Owning restaurant | Require a verified, matching payment recorded in `paid_at`. |
| `ACCEPTED` → `READY` | Owning restaurant | Save the new status and insert the due dispatch job in one transaction. |
| `READY` → `PICKED_UP` | Assigned rider | Require the caller's active assignment. |
| `PICKED_UP` → `DELIVERED` | Assigned rider | Release the active assignment in the same transaction. Keep the row for history. |
| `PLACED` → `CANCELLED` | Owning customer, owning restaurant, or admin | Close the order. Keep any recorded payment available for reconciliation. |
| `ACCEPTED` → `CANCELLED` | Owning restaurant or admin | Close the order and keep its payment for reconciliation. |
| `READY` → `CANCELLED` | Admin | Finish the job, cancel any pending offer, and release any active assignment in the same transaction. |

`DELIVERED` and `CANCELLED` are terminal. An unrecognized status is a 400. A recognized state that cannot be reached from the current state, including an otherwise authorized repeat of the same state, returns 409. The order is visible to its customer, its restaurant, its assigned rider, and admins. Use 403 when a caller may see the order and lacks permission for the action. Use 404 when it falls outside the caller's visibility. Customers can track their own orders.

### Order creation and payment

- Once the route uses persisted orders, a create with a new key returns 201. A replay for the same customer and normalized create payload returns 200 with the current order. Reuse of the key with a different payload returns 409. The database uniqueness constraint selects one winner under concurrent inserts. The creation function compares the request's order details with the winning row.
- A verified success event with a matching amount records the first payment timestamp and leaves the order status as it was. A repeat provider event is handled idempotently after verification. A distinct event for an already paid order is recorded for reconciliation without changing the first timestamp. For a valid payment arriving after cancellation, record the event and the payment timestamp if absent. The order stays cancelled. Refund processing is outside this model.
- Store and compare money as fixed-precision decimals. The transport continues to expose numeric `total` and `data.amount`. Confirm the evaluator's units and rounding, and choose the authoritative source of totals before wiring payments or persisted order creation to the public endpoints.

### Offer acceptance and capacity

An accepted offer is the rider's assignment while the order stays `READY`. The order becomes `PICKED_UP` when the assigned rider collects it.

1. Run each mutation in `transaction.atomic()`. Lock the order first, then the rider if capacity can change, then the related offer or job as needed. Use the same order in HTTP services and worker code.
2. Under the locks, check that the caller owns the offer. A retry for an already accepted offer returns its original acceptance, even after release. For a new acceptance, require a pending offer on a `READY` order and a time strictly before `expires_at`. The deadline is 30 seconds after issue. A late acceptance returns 409 even if the worker has yet to mark it expired.
3. After acquiring the rider row lock, count that rider's offers where `status=ACCEPTED` and `released_at IS NULL`. Operations that reserve or release capacity acquire the same lock. With room available, mark the offer accepted, set `accepted_at`, and finish the job together. A pending offer consumes zero slots. When a rider fills up before accepting, close that offer and make the job due again.
4. The worker reads due job IDs, locks the corresponding order, and rechecks the job and order state before making changes. For an unassigned `READY` order it chooses the nearest eligible rider to the pickup point inside the configured radius. It writes the offer and reschedules the job for the offer deadline together. On expiry it marks the offer expired and tries the next eligible rider. When none is available, it schedules a later attempt. Radius, retry interval, and exhaustion policy are open.

PostgreSQL row locks serialize conflicting updates, and the offer's conditional unique constraint also prevents duplicate assignments for one order. Keeping the dispatch job with the transition removes the failure window between committing `READY` and enqueueing work. The worker can revisit committed due jobs after a restart. [Django row locking](https://docs.djangoproject.com/en/5.2/ref/models/querysets/#select-for-update) · [Django transaction callbacks](https://docs.djangoproject.com/en/5.2/topics/db/transactions/#timing-of-execution)

## Implementation and verification

1. Add the custom user, restaurant, and order models. Verify creation and idempotency with SQLite for local development and PostgreSQL for concurrent retries. Add history and exercise ownership and transitions before exposing persisted orders through the current routes.
2. Add payment events and the payment guard. Test matching amounts, duplicate events, and payment racing restaurant acceptance or cancellation.
3. Add latest locations, dispatch jobs, and offers. Start with one indexed latest-location row per rider. Measure write and nearest-rider query performance before choosing a geospatial index or a separate location store.
4. Use PostgreSQL `TransactionTestCase` tests with separate connections for concurrent creates, two consumers of one offer, two orders competing for one capacity slot, and acceptance racing expiry or cancellation. Verify dispatch jobs roll back with failed `READY` transitions and survive a worker restart. Verify terminal releases and the exact 30- and 60-second boundaries. [Django row-lock testing](https://docs.djangoproject.com/en/5.2/ref/models/querysets/#select-for-update)
5. Wire tracking and support to committed records. Tracking can read the current assignment and latest rider location. Support can use status history and verified payment data to ground its replies.

Settle the required order fields, drop-off payload, currency rules, and authoritative pricing source before implementing the create-order endpoint. Confirm cancellation permissions with Abdus before making the transition table part of the public API.
