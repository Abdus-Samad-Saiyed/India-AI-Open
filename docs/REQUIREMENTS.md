# Round 2 requirements checklist

The HTTP tests are in [api/tests.py](../api/tests.py). [Order tests](../api/test_orders.py) cover persistence and transitions. [Dispatch tests](../api/test_dispatch.py) cover race behavior on PostgreSQL and live tracking.

- [x] Route all ten required API endpoints and serve OpenAPI JSON at `/docs`. Verify exact methods, paths, and documented operations.
- [x] Preserve evaluator payloads. Verify order fields and the idempotency header, actor counts and shape, rider offers, and the payment envelope.
- [x] Gate the evaluation actor endpoint. Verify it returns 404 by default and creates real actors and JWTs when enabled.
- [x] Exercise input validation, consistent errors, and live SSE event framing.
- [x] Persist new orders in a standalone creation function. Verify customer-scoped keys, matching replays, payload conflicts, and database uniqueness.
- [x] Record matching payment events by unique provider ID and require payment before restaurant acceptance. Verify duplicate events, mismatched amounts, and wrong-restaurant attempts through the order functions.
- [x] Save one due dispatch job with the `ACCEPTED` to `READY` transition. Verify ownership and status guards, duplicate attempts, and rollback when the job insert fails.
- [x] M1 JWT roles, ownership, and input validation for customers, restaurants, riders, and admins.
- [x] M2 Order transitions, cancellation, and idempotent creation. Verify illegal transitions and concurrent retries.
- [x] M3 Indexed rider-location writes, nearest queries, and offline detection after 60 seconds.
- [x] M4 Separate dispatch process, nearest eligible rider, 30-second expiry, late acceptance, and concurrent rider capacity. Two local PostgreSQL HTTP runs with 100 riders delivered 300 orders in 49.83 and 51.32 seconds, both with zero duplicate assignments. The PostgreSQL race test also contests the last rider slot.
- [x] M5 Live tracking and updating ETA for the authorized customer.
- [x] M6 Signed and replay-safe payments, freshness and amount checks, and the payment gate before acceptance.
- [x] M7 Support answers use actual records and classify the current delay. The model's tool-call response is mocked in the automated test. The local browser flow exercises the database-backed tool selection fallback.
- [x] Engineering implementation includes tests, a local testing page, and deployment instructions.
- [ ] Publish the reviewed commits and verify the deployed URL in an incognito window.
- [ ] Optional dispatch race tests, a simulator for 200 orders and 100 moving riders, and bonus features if time permits.
