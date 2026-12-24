# Round 2 requirements checklist

The contract smoke tests in [api/tests.py](../api/tests.py) exercise this iteration's HTTP boundary. The complete business behaviors remain open below.

- [x] Route all ten required API endpoints and serve OpenAPI JSON at `/docs`. Verify exact methods, paths, and documented operations.
- [x] Preserve evaluator payloads. Verify order fields and the idempotency header, actor counts and shape, rider offers, and the payment envelope.
- [x] Gate the evaluation actor endpoint. Verify it returns 404 by default and fixtures when enabled.
- [x] Exercise basic validation, consistent errors, and one correctly framed sample SSE event.
- [x] Persist new orders in a standalone creation function. Verify customer-scoped keys, matching replays, payload conflicts, and database uniqueness.
- [x] Record matching payment events by unique provider ID and require payment before restaurant acceptance. Verify duplicate events, mismatched amounts, and wrong-restaurant attempts through the order functions.
- [x] Save one due dispatch job with the `ACCEPTED` to `READY` transition. Verify ownership and status guards, duplicate attempts, and rollback when the job insert fails.
- [ ] M1 JWT roles, ownership, and operational validation. Verify access boundaries for customers, restaurants, riders, and admins.
- [ ] M2 Order state machine, cancellation, and idempotent creation. Verify illegal transitions and concurrent retries.
- [ ] M3 Efficient rider-location writes, nearest queries, and offline detection after 60 seconds. Verify five-second pings and expiry.
- [ ] M4 Queue-driven dispatch outside HTTP requests. Verify nearest eligible rider selection, 30-second offer expiry, late acceptance, and rider capacity under concurrency. Run the evaluator scenario of 100 riders and 300 orders over two minutes and check for zero double assignments.
- [ ] M5 Live tracking and updating ETA. Verify observable location and status updates for the authorized customer.
- [ ] M6 Signed and replay-safe payments. Verify signature and freshness checks, duplicate events, and the payment gate before order acceptance.
- [ ] M7 Grounded AI support and operational delay classification. Verify answers and categories against actual order data.
- [ ] Engineering submission. Publish the public repository and a working link, document deployment configuration, and check the link in an incognito window.
- [ ] Optional dispatch race tests, a simulator for 200 orders and 100 moving riders, and bonus features if time permits.
