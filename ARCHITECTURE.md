# Tomato architecture

Tomato is a Django app with a separate process for dispatch. The API records orders, payments, and rider pings. The worker acts on durable jobs in PostgreSQL. Customers subscribe to delivery updates through the same app that serves the [test page](README.md#try-a-delivery-on-railway).

```mermaid
flowchart LR
    Client["Test page or API client"] -->|HTTPS and bearer tokens| Web["Django API on Uvicorn"]
    Payment["Mock payment provider"] -->|Signed webhook| Web
    Web -->|Tracking updates over SSE| Client
    Web -->|Reads and writes| DB[(PostgreSQL)]
    Worker["Dispatch worker"] -->|Polls jobs and writes offers| DB
    Web -->|Support tool choice when configured| Model["OpenAI"]
```

Railway runs the web app, worker, and PostgreSQL on one VM, with PostgreSQL reachable over the VM's loopback interface. Both processes use the same database settings. Django uses SQLite for a quick local demo. PostgreSQL is the target for concurrent dispatch because the design relies on row locks.

## Main decisions

I chose to check the evaluator API first and add the order rules in stages. My main dispatch decision was that marking an order ready and saving its dispatch job had to happen in the same transaction. Codex proposed putting the queue in PostgreSQL and implemented the locks that protect assignment and capacity. [Dispatch queue commit](https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/1fddc287721f0025d8fb8ed46d83977cc1173d9bb75166e464714f72a927200a)

| Decision | Why it fits Tomato | Cost or limit |
| --- | --- | --- |
| Contract-first development and plain Django views | Fixed evaluator routes and payloads could be tested before building persistence. Django supplies authentication, migrations, and transactions. Direct handlers keep the request path easy to follow. | Views handle validation and response formatting explicitly. |
| PostgreSQL job table and a separate worker | Due jobs stay in the database so the worker can pick them up after a restart. | Polling adds regular database reads, and the queue shares the database with the API. |
| One latest-location row per rider | Nearby searches and offline checks need the latest ping. Upserting one row keeps storage proportional to the number of riders. | PostgreSQL narrows the candidates with basic indexes. Dense areas increase the number of distances the worker computes. |
| Server-sent events for customer tracking | Tracking sends status and location in one direction. Riders write locations through their existing HTTP endpoint. | Each connected client polls the database through Django. The number of reads grows with the number of streams. |
| Application-owned support answers | The model can select a tool. Python reads the authorized order and formats the answer from saved data. | Support covers a small set of order questions and relies on the status and timestamps the app records. |

The [decision timeline](docs/DECISION_TIMELINE.md) records how the design developed. I explain how I used Codex in [Contributions and AI use](docs/CONTRIBUTIONS.md).

## API call flow

[tomato/urls.py](tomato/urls.py) matches the path to a handler. The handlers in [api/views.py](api/views.py) check the HTTP method, verify the caller where required, validate input, and return JSON or a tracking stream. Use the exact paths below and send JWTs as `Authorization: Bearer <token>`.

Protected routes call `api_user`, which uses [auth.token_user](api/auth.py) to verify the JWT and load the current account. Rider routes use `rider_for_request` to check that the profile belongs to that account. Order reads and updates use `visible_order` to check access to the requested order.

| Request | Handler | What it calls or returns |
| --- | --- | --- |
| `GET /` | `workbench` | Renders the test page. Its buttons call the same endpoints an API client uses. |
| `GET /api/health` | `health` | Returns `{"status":"ok"}` from the web process. |
| `GET /docs` or `GET /openapi.json` | `documentation.openapi` | Returns the OpenAPI schema. |
| `POST /api/token` | `login` | Checks username and password with Django, then calls `auth.issue_token` and returns the token, role, and actor ID. |
| `POST /api/eval/actors` | `create_actors` | Checks the evaluator flag, creates test accounts and profiles, and calls `auth.issue_token` for each actor. |
| `POST /api/orders` | `create_order` | Checks the customer, key, and order details, then calls `orders.create_order`. |
| `GET /api/orders/:id` | `get_order` | Uses `visible_order` to check access and returns `id`, `status`, `total`, and `paid`. |
| `POST /api/orders/:id/status` | `update_status` | Checks access and sends `ACCEPTED`, `READY`, or `CANCELLED` to `orders.accept_order`, `orders.mark_order_ready`, or `orders.cancel_order`. Pickup and delivery go to `orders.advance_delivery`. |
| `GET /api/orders/:id/track` | `track_order` | Checks that the caller is the order’s customer and streams snapshots through `tracking.async_tracking_stream` on ASGI. |
| `POST /api/payments/webhook` | `payment_webhook` | Checks the signature and event body, then calls `orders.record_payment`. |
| `POST /api/riders/:id/location` | `update_location` | Checks rider ownership, validates coordinates, applies the rate limit, and replaces the rider’s latest location. |
| `GET /api/riders/:id/offers` | `list_offers` | Checks rider ownership and calls `dispatch.pending_offers`. Returns `{"offers":[{"offer_id":"...","order_id":"..."}]}`. |
| `POST /api/riders/:id/offers/:offerId/accept` | `accept_offer` | Checks rider ownership and calls `dispatch.accept_offer` to claim the offer. The body can be empty or a JSON object. |
| `POST /api/support/ask` | `ask_support` | Checks access to the supplied `order_id` and the rate limit, then passes the order and `question` to `support.support_answer`. Returns the answer, delay reason, and tool calls. |
| `GET /api/admin/dispatch` | `dispatch_summary` | Requires an admin token. Returns `waiting_orders`, `expired_offers`, and `offline_riders`. |

For example, `POST /api/orders/:id/status` with `{"status":"READY"}` runs `update_status` → `orders.mark_order_ready` → a database transaction that saves the order and its job. The view returns the order. The separate worker later reads the due job through `run_dispatch_batch` → `dispatch_order` and creates the offer.

Errors share the shape `{"error":{"code":"INVALID_REQUEST","message":"..."}}`. HTTP 400 covers invalid input, 401 missing or invalid credentials, 403 a disallowed action, 404 a missing or hidden resource, and 409 a conflict. Wrong methods return 405 with an `Allow` header. Rate limits return 429 with `Retry-After` in seconds.

In the dispatch summary, waiting orders are ready orders with jobs, including orders with pending offers. Expired offers include any pending offer past its deadline. Offline riders are active rider accounts without a ping in the last 60 seconds.

### Evaluator actors

With `EVAL_ENABLED=true`, send a request like this to `POST /api/eval/actors`.

```json
{"riders":2,"restaurants":1,"customers":1,"near":{"lat":28.61,"lng":77.21},"rider_capacity":2}
```

The endpoint initializes riders and restaurants at `near`. It returns arrays named `riders`, `restaurants`, and `customers`. Every actor has `id` and `token`, and each rider also has `capacity`. The endpoint returns 404 when disabled.

## Data model

| Model | What it stores |
| --- | --- |
| `User` | An account with a customer, restaurant, rider, or admin role. |
| `Restaurant` and `Rider` | Profiles linked to their owner accounts. Restaurants store pickup coordinates and riders store their carrying capacity. |
| `RiderLocation` | The latest coordinates and timestamp for one rider. |
| `Order` | The customer, restaurant, state, total, drop-off coordinates, idempotency key, and payment timestamp. |
| `PaymentEvent` | A payment tied to an order. The provider event ID is unique. |
| `DispatchJob` | One row per ready order that needs dispatch work, with the time it is next due. |
| `Offer` | A rider offer with an expiry. An accepted offer records the assignment, and its release timestamp shows when the slot is free again. |

These records keep the order's public state separate from payment and assignment. A paid order can still be `PLACED` while the restaurant decides. A `READY` order can already have an assigned rider waiting for pickup.

## Order and payment lifecycle

| From | To | Who can do it | Effect |
| --- | --- | --- | --- |
| New | `PLACED` | Customer | Save the order under the customer’s idempotency key. |
| `PLACED` | `ACCEPTED` | Owning restaurant | Require a recorded payment matching the total. |
| `ACCEPTED` | `READY` | Owning restaurant | Save a due job in the same transaction as the status change. |
| `READY` | `PICKED_UP` | Assigned rider | Record collection. |
| `PICKED_UP` | `DELIVERED` | Assigned rider | Release the rider’s slot. |
| `PLACED` | `CANCELLED` | Owning customer, owning restaurant, or admin | Close the order and keep any payment record. |
| `ACCEPTED` | `CANCELLED` | Owning restaurant or admin | Close the order and keep its payment record. |
| `READY` | `CANCELLED` | Admin | Clear pending dispatch work and release any assigned slot. |

`DELIVERED` and `CANCELLED` are terminal. The database requires a payment timestamp for accepted, ready, picked-up, and delivered orders. One dispatch job per order is enforced by the job’s primary key. A job insert failure also rolls back the ready status.

### Order creation and retries

Send `Idempotency-Key` and a JSON body with `restaurant_id`, a numeric `total`, and optional `delivery_location` with `lat` and `lng`. The create-order fields are a project convention. The simulation treats the submitted total as the agreed price and stores it as a decimal with at most two places. Creation returns 201 and the order’s `Location` header. A matching retry by the same customer returns 200 and the saved order. A different restaurant, total, or drop-off for the same key returns 409.

### Payment webhook

```json
{"id":"provider-event-1","type":"payment.succeeded","data":{"order_id":"...","amount":250}}
```

Send `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256>`. Sign the timestamp, a dot, and the exact raw body. The view allows five minutes of clock difference and returns 401 for an invalid or stale signature. The order function checks the amount in the same units as the order total, then saves the unique event and first payment timestamp together. A replay or mismatched amount returns 409.

## Dispatch and concurrency

The worker polls every half second for up to 100 due jobs, ordered by the next run time. On PostgreSQL it locks each order with `SELECT FOR UPDATE SKIP LOCKED`, so a second worker can move past an order another worker is handling. The worker checks that the order is still ready and its job is still due under that lock.

- **Finding a rider.** The worker looks for active accounts with fresh locations in an indexed latitude band. It filters out riders at capacity, counting unexpired pending offers and unreleased accepted offers. It uses Haversine distance to find a candidate within 5 km of the restaurant. Before creating the offer it locks the chosen rider and rechecks freshness and capacity.
- **One assignment per order.** A conditional uniqueness constraint allows one pending or accepted offer for an order. An accepted offer is the assignment. The accept request locks the order, then the rider, refreshes the offer, and rechecks the deadline and the rider's active assignments before saving acceptance and deleting the job. Two different orders competing for the same last slot serialize on the rider row.
- **Timeout and retry.** A new offer lasts 30 seconds, and its job becomes due at the deadline. The accept API rejects a late request even if the worker has yet to process the timeout. The worker marks the offer expired and looks for another eligible rider, excluding riders offered that order in the last 60 seconds. With no candidate, it schedules another try in five seconds.
- **Optional two-order batching.** With `ROUTE_BATCHING_ENABLED=true`, a rider with capacity two and an accepted order still awaiting pickup can be preferred for a second order from the same restaurant. Drop-offs must be at most 500 m apart, and the rider can be at most 250 m farther from pickup than the nearest eligible rider. Both orders still have independent deadlines and transitions. The default dispatch mode selects the nearest eligible rider.

For example, if a rider accepts at the same time the worker checks an expired offer, both paths need the same order lock. Acceptance before the cutoff saves the assignment and removes the job. Once the deadline has passed, a pending offer cannot become a new assignment through that request.

[Dispatch implementation](api/dispatch.py) · [Worker command](api/management/commands/run_dispatch.py) · [Expiry and capacity tests](api/test_dispatch.py)

## Rider locations and tracking

An authenticated rider can update only their own location. Each valid ping upserts the latest latitude, longitude, and database timestamp. A rider is offline after 60 seconds without a ping. With 100 riders pinging every five seconds, the API expects about 20 location writes per second. The individual indexes on latitude and last-seen time narrow candidates before distance calculations. The default Python selection is a linear pass over the remaining candidates.

An order's customer gets an SSE snapshot at connection and upon changes. The app checks committed data about once a second and sends a keep-alive about every 15 seconds when nothing has changed. Delivery, cancellation, or the two-minute stream limit closes the connection. Reconnecting gives the customer the latest snapshot.

The ETA uses straight-line distance, a 1.25 route factor, and a speed of 18 km/h. Before pickup it includes the trip to the restaurant, the trip to the drop-off, and a two-minute pickup allowance. After pickup it estimates the remaining trip to the drop-off. If the order has no drop-off coordinates, it uses the restaurant. A stale or missing rider location makes the active ETA unavailable. Delivery sets it to zero.

## API access and support

Django verifies JWTs and checks the account's current role and active status. The views check order or rider ownership before handling a request. `/api/eval/actors` provisions test accounts when `EVAL_ENABLED=true`. The admin dispatch summary requires an admin token and returns aggregate counts from the same tables.

The release on GitHub applies per-account limits to location updates and support calls. It counts valid requests in fixed one-minute windows using Django's in-memory cache. The limits are 60 pings per rider and 20 support requests per account. Excess calls return HTTP 429 with `Retry-After`. Multiple web processes would need shared counters for those limits to apply across processes.

Django resolves the order and checks access before invoking support. If configured, OpenAI receives the question and can select `get_order_status` or `check_order_delay`. The tools take no model-provided arguments. Python reads the selected order, computes its delay reason, and formats the answer. The live Railway version selects the tool from the question using the built-in fallback. The OpenAI selection path has a mocked test and awaits live verification.

## Verification and operating limits

- **Automated tests.** All 50 passed on PostgreSQL. The [API tests](api/tests.py) cover evaluator routes, roles, signed payments, support, and rate limits. The [order tests](api/test_orders.py) cover concurrent creation and rollback if job creation fails. The [dispatch tests](api/test_dispatch.py) cover late offers, rider capacity, tracking, and the admin summary.
- **Local simulation.** Earlier runs with 100 riders delivered 300 orders in 49.83 and 51.32 seconds with zero observed double assignments. The [moving-rider simulator](README.md#run-the-moving-rider-simulator) and [two-order browser demo](README.md#try-route-batching) exercise the newer code.
- **Public demo.** The earlier Railway release completed one delivery over HTTPS, including a signed test payment and live ETA updates. The batching demo, rate limits, simulator, and admin summary have been checked locally on the newer code.
- **Scale boundary.** These runs give evidence at test scale. Sustained daily throughput and peak tracking concurrency still need measurement. One host keeps the deployment simple and puts the app, worker, and database in the same failure domain.

[Feature status and test steps](README.md#feature-status) · [Decision timeline](docs/DECISION_TIMELINE.md)
