# Tomato API contract

The Round 2 brief specifies the routes, the evaluator payloads, and the order response fields. The complete stub interface is available as OpenAPI 3.0.3 JSON at `GET /docs`. The URL patterns omit trailing slashes.

## Evaluator requirements

- `POST /api/orders` requires an `Idempotency-Key` header. Order JSON includes `id`, `status`, and `total`.
- `GET /api/riders/:id/offers` returns `{"offers":[{"offer_id":"...","order_id":"..."}]}`.
- `POST /api/eval/actors` accepts `{"riders":2,"restaurants":1,"customers":1,"near":{"lat":28.61,"lng":77.21},"rider_capacity":2}`. It returns the three requested arrays. Riders have `id`, `token`, and `capacity`. Restaurants and customers have `id` and `token`. Set `EVAL_ENABLED=true` to enable the endpoint. The default returns 404. Tokens are fixture strings.
- `POST /api/payments/webhook` accepts `{"id":"...","type":"payment.succeeded","data":{"order_id":"...","amount":250}}` and requires `X-Signature`. The eventual signature format is `t=<unix seconds>,v1=<hex HMAC-SHA256>` over the timestamp, a dot, and the exact raw body. The stub checks header presence and returns `processed: false`. Configure the evaluator-provided secret through `PAYMENT_WEBHOOK_SECRET` when implementing verification.

## Provisional conventions

| Endpoint | Stub convention |
|---|---|
| Create order | Accepts a JSON object with an optional illustrative `total`, which defaults to 250. Returns 201 with a `Location` header and a fixture ID derived from the supplied key. |
| Read order | Returns a 200 fixture for the supplied ID with status `PLACED` and total 250. |
| Update order status | Accepts `{"status":"READY"}` or another known status, including provisional `CANCELLED`. Returns a 200 fixture with the requested status. |
| Update rider location | Accepts `{"lat":28.6,"lng":77.2}`. Returns 200 with `rider_id`, the coordinates, and `online`. |
| Accept offer | Accepts an empty request or JSON object. Returns a 200 fixture with `offer_id`, `order_id`, `rider_id`, and `status`. |
| Track order | Sends one `tracking` SSE event with `id`, `status`, `total`, `rider_location`, and `eta_seconds`, then closes. |
| Payment webhook | Returns 200 with the event ID, `processed: false`, and a diagnostic message. |
| Ask support | Accepts `{"order_id":"...","question":"..."}`. Returns 200 with `order_id`, `answer`, `delay_reason: null`, and `tool_calls: []`. |

Each response carries `X-Tomato-Mode: stub`. JSON errors use the envelope `{"error":{"code":"INVALID_REQUEST","message":"..."}}`. Invalid input returns 400. Unsupported methods return 405 with `Allow`.

The mock limits actor counts to 10,000 per role and validates coordinates and numeric amounts. The fixtures are independent across requests. Order creation repeats 201 for the same key, and reads and tracking use their own fixed fixtures.

Order items, currency and money units, server-derived totals, role-specific transitions, cancellation rules, and idempotency replay behavior remain open. Dispatch radius and exhaustion policy, payment freshness tolerance, SSE authorization and reconnection, and support delay categories also need decisions before those features are implemented.

See the [proposed persisted model and state machine](ORDER_DESIGN.md) for the transition and replay rules under review.
