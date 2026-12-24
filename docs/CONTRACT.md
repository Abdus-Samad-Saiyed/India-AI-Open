# Tomato API contract

OpenAPI 3.0.3 JSON is served at `GET /docs`. Paths omit trailing slashes. Send JWTs as `Authorization: Bearer <token>`.

| Method and path | Input and access |
| --- | --- |
| `POST /api/token` | A Django username and password. Returns the actor ID, role, and bearer token. |
| `POST /api/orders` | Customer. Send `Idempotency-Key`, `restaurant_id`, numeric `total`, and optional `delivery_location` with `lat` and `lng`. |
| `GET /api/orders/:id` | Owning customer, order restaurant, assigned rider, or admin. Includes `id`, `status`, `total`, and `paid`. |
| `POST /api/orders/:id/status` | Send `{"status":"READY"}` or another valid target. Access follows the [transition table](ORDER_DESIGN.md). |
| `GET /api/orders/:id/track` | Owning customer. SSE `tracking` events contain the status, rider location, and ETA in seconds. |
| `POST /api/riders/:id/location` | That rider. Send `{"lat":28.61,"lng":77.21}`. |
| `GET /api/riders/:id/offers` | That rider. Returns `{"offers":[{"offer_id":"...","order_id":"..."}]}` for pending, unexpired offers. |
| `POST /api/riders/:id/offers/:offerId/accept` | That rider. Accepts an empty request body or a JSON object. |
| `POST /api/eval/actors` | With `EVAL_ENABLED=true`, creates actors and their tokens. |
| `POST /api/payments/webhook` | Signed provider event. See below. |
| `POST /api/support/ask` | Owning customer or admin. Send `order_id` and `question`. Returns `answer`, `delay_reason`, and the selected `tool_calls`. |

Order creation returns 201 and a `Location` header. Repeating the key for the same customer and order details returns 200 with the saved order. Changing the restaurant, total, or drop-off with the same key returns 409.

The create-order fields are a project convention because the brief specifies the route and response fields without a full request schema. The simulation uses the supplied total as the agreed price. Payment compares the amount to that total in the same units and allows at most two decimal places. There is no menu or currency conversion. If drop-off coordinates are absent, the tracking estimate uses the restaurant as the fallback destination.

## Evaluator actors

```json
{"riders":2,"restaurants":1,"customers":1,"near":{"lat":28.61,"lng":77.21},"rider_capacity":2}
```

The response has rider, restaurant, and customer arrays. Each actor has `id` and `token`. Rider objects also have `capacity`. The hook initializes riders and restaurants at `near` and returns 404 when disabled.

## Payment webhook

```json
{"id":"provider-event-1","type":"payment.succeeded","data":{"order_id":"...","amount":250}}
```

The `X-Signature` header is `t=<unix seconds>,v1=<hex HMAC-SHA256>`. Sign the timestamp, a dot, and the exact raw body. The verifier accepts timestamps within five minutes of server time. Invalid or stale signatures return 401. A replay returns 409 and leaves the first payment record intact. An amount mismatch returns 409.

## Errors and tracking

Errors use `{"error":{"code":"INVALID_REQUEST","message":"..."}}`. Invalid input returns 400. Missing or invalid credentials return 401. A visible resource with a prohibited action returns 403. A missing resource or a resource outside the account's visibility returns 404. State and idempotency conflicts return 409. Unsupported methods return 405 with `Allow`.

Tracking sends the current snapshot on connection and emits changes as they occur. A stale or unassigned rider has no fresh location, and its ETA can be null. A connection closes after two minutes, delivery, or cancellation. Reconnect to receive the latest snapshot.
