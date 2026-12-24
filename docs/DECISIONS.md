# Engineering Decision Log

This is a living record of the engineering decisions made during the India AI Open project. Maintain it in `docs/DECISIONS.md` throughout development.

## DEC-001 — Backend track selection

**Decision by Abdus:** Select Software Engineer (Backend) over Forward Deployed Engineer, Full Stack Developer and other tracks.

**Reasoning:**
- My experience with using AI agents exceeds my experience building them.
- With potentially hidden evaluation datasets, FDE submissions may converge on generic RAG implementations, making meaningful differentiation difficult.
- Backend engineering offers more deterministic correctness criteria and aligns better with my experience in system design, concurrency, state management and business logic.

## DEC-002 — Questioning underspecified requirements

**Decision by Abdus:** Do not assume requirements beyond those explicitly specified or logically necessary.

During the initial sample microVM challenge, I questioned whether arbitrary guest images needed to be supported, where the VMs would reside, and what infrastructure the evaluator would provide.

**Principle:** Establish the actual problem boundaries before committing to an implementation. Identify ambiguities and document assumptions rather than silently inventing requirements.

Although the actual Round 2 challenge is Tomato rather than microVM provisioning, this principle remains applicable.

## DEC-003 — Agile, prototype-first development

**Decision by Abdus:** Build a minimal functional prototype before introducing more complex safeguards and optimisations.

My original reasoning:

> Level 2 requires additional safeguards around idempotency, scaling, checking for potential crashes and preventing overcharges. Level 1's bar would become harder to meet if we keep Level 2 in mind. Instead, we're gonna do an agile style prototype.

The intention is not to disregard mandatory reliability requirements. It is to introduce complexity when the relevant iteration requires it, rather than prematurely implementing speculative infrastructure.

**Principles:**
- Design for extension; implement for necessity.
- Measure before optimising.
- Keep every completed iteration runnable and testable.
- Avoid unnecessary dependencies and architectural complexity.

## DEC-004 — Contract-first development

**Decision by Abdus:**

> My strategy is to first sketch out the required API contracts as Django views (or FastAPI?), then start working layer by layer.

The API defines externally observable system behaviour. Establishing these contracts before implementing the underlying layers gives us clear implementation targets and testable interface boundaries.

The first iteration should contain all required endpoints returning dummy outputs.

Subsequent iterations progressively replace those outputs with genuine implementations.

## DEC-005 — Framework selection

**Decision:** Django.

**Assistant recommendation subsequently adopted by Abdus.**

Reasons:
- Existing familiarity and development experience.
- Built-in ORM, migrations and transaction management.
- Suitability for a stateful application with relational data and transactional invariants.
- Reduced implementation overhead within the competition deadline.

The initial skeleton uses plain Django rather than introducing Django REST Framework or additional dependencies without an established need.

## DEC-006 — Modular monolith

**Provisional implementation decision by assistant.**

Use one deployable Django project with clearly separated functional modules:

- Orders
- Riders and dispatch
- Payments
- Tracking
- Support
- Evaluation

The challenge expressly permits a single deployable with clear modules. Independent services should only be introduced if justified by actual architectural needs.

The dispatch worker must nevertheless execute asynchronously outside the HTTP request, as explicitly mandated.

## DEC-007 — SSE tracking

**Provisional implementation decision by assistant.**

Select Server-Sent Events for customer tracking.

The primary data flow is unidirectional, from server to customer. Rider location ingestion uses a separate HTTP endpoint.

SSE potentially avoids the additional complexity of bidirectional WebSocket communication for this particular feature. Reconsider if implementation requirements justify it.

## DEC-008 — Explicit prototype boundaries

**Implementation decision by assistant.**

The initial skeleton should:

- Preserve exact evaluator endpoints and explicitly specified schemas.
- Use deterministic dummy responses.
- Mark responses with `X-Tomato-Mode: stub`.
- Serve OpenAPI JSON at `/docs`.
- Disable the evaluation hook by default using `EVAL_ENABLED`.
- Keep unspecified payload conventions documented in `docs/CONTRACT.md`.
- Avoid representing dummy tokens, payments or assignments as genuine functionality.

## DEC-009 — Requirements verification

**Assistant recommendation based on Round 1 feedback.**

Maintain explicit traceability between challenge requirements, implementation and tests.

Round 1 marks were lost partly because explicit deliverables, such as complexity annotations and retry pseudocode, were omitted despite the underlying reasoning being largely correct.

For Round 2, every mandatory requirement must have an identifiable implementation and verification method.

## DEC-010 — Local development environment

**Decision by Abdus:** Continue implementation using Codex in the local Windows workspace:

`S:\India-AI-Open`

A previous Django skeleton was created and passed 16 contract smoke tests in a remote workspace. GitHub rejected the attempted commit with HTTP 403, so a verified patch and ZIP were produced instead.

Do not assume the skeleton has already been committed. Inspect local and remote Git state.

## DEC-011 — Local API skeleton

**23 December 2026.** Abdus requested the minimal endpoint skeleton. The assistant implemented and verified this iteration.

The Windows workspace was empty. The GitHub repository contained the initial license commit, so the assistant cloned it and reconstructed the skeleton from the full challenge brief and the recorded prototype source. The earlier ZIP and patch were unavailable locally.

The implementation retains plain Django 5.2 and keeps tracking in its own module. Django REST Framework and a persistent fixture store were considered unnecessary for exercising the HTTP contracts. Fixture IDs and responses are repeatable, and separate calls have independent state. The tracking route emits one SSE sample, and the payment route reports `processed: false`.

Python 3.14 was selected because the local default, Python 3.15, is outside Django 5.2's documented support range. On Windows, Django 5.2.20 reported no system-check issues and passed 18 contract smoke tests. A live HTTP check also verified OpenAPI, order creation, the SSE response, and actor fixture counts for 100 riders, 10 restaurants, and 200 customers.

See [contract assumptions](CONTRACT.md), [requirement coverage](REQUIREMENTS.md), and [smoke tests](../api/tests.py).

## DEC-012 — Order lifecycle and Django data model

**23 December 2026. Proposed by the assistant at Abdus's request.** Review the data model and transition rules before replacing the dummy endpoints.

Keep one public order state machine, with verified payments and rider offers recorded alongside the order. Treat an accepted offer as the assignment so acceptance, capacity, and release have one row to update. Encoding payment or offer progress as order statuses would add states to the required order path. Keep a small status history so support can explain delays from recorded events.

Use PostgreSQL uniqueness and row locks for assignment and capacity. Keep a dispatch job in the same database transaction as the READY transition. This adds a worker poll and one job row per ready order, while keeping durable dispatch in the first deployable without requiring a separate broker. A callback that publishes after the commit would leave a window in which the order is READY and its dispatch work has yet to be recorded.

The cancellation matrix, replay responses, and one-profile-per-account assumption are proposals. Pricing and payload conventions remain open. There are no migrations or new runtime behavior in this design iteration. See [the model, transition table, and proposed tests](ORDER_DESIGN.md).

## DEC-013 — Keep the skeleton easy to read

**23 December 2026.** Abdus asked for a simpler code structure and a clear record of contributions for the submission walkthrough. The assistant consolidated the stub views and routing.

One views file and one route table make the API easy to follow from a URL to its response. OpenAPI stays in a separate file because its schema takes up most of that module. The app can split a view out when its implementation grows enough to need its own file.

All 18 contract tests passed. A comparison of 16 responses before and after the cleanup matched on status, headers, and body, including the evaluator hook and the sample SSE event.

### Contributions for the walkthrough

- **Abdus** chose the backend track and the contract-first, prototype-first approach, adopted Django, and asked to review the domain model before replacing the stubs. He also set the direction to keep the code simple and make contributions traceable.
- **Codex** wired and tested the dummy endpoints, proposed SSE and the model and transaction boundaries, and consolidated the views and routes. The [order design](ORDER_DESIGN.md) records proposed rules for Abdus to review, especially cancellation permissions, pricing, and replay behavior.
- **Repository history** uses one commit per completed piece of work, with subjects that name the actual change. Pushes follow reviewed checkpoints. Commit bodies and this log document who contributed the design and implementation.

## DEC-014 — Use plain views for the skeleton

**24 December 2026.** Abdus asked to remove the custom decorators and keep the project straightforward enough to explain in a student walkthrough. Codex removed the shared view wrapper and validation exception. Each view now checks its own HTTP method, validates its input, and returns its response. Small helpers handle the shared JSON format and repeated checks.

The 18 contract tests passed, and 63 sampled requests produced the same status, headers, and body before and after the change.

## DEC-015 — Persist the first order

**24 December 2026.** Abdus asked for the initial Django models, migrations, and idempotency tests while keeping the HTTP endpoints as dummies. Codex proposed and implemented the first slice.

Use a custom Django user in the first migration, a restaurant owned by one account, and an order linked to its customer and restaurant. Store the total as an exact decimal. The creation function receives the amount directly for now. Menu and pricing rules are still open.

Use a database uniqueness constraint on the customer and idempotency key with Django's `get_or_create()`. An order already records the restaurant and total, so a repeat can compare those two values directly. A separate idempotency table or fingerprint would duplicate those fields in this slice. The unique key survives process restarts and lets customers use the same key independently. [Django get_or_create](https://docs.djangoproject.com/en/5.2/ref/models/querysets/#get-or-create)

SQLite is the default for local setup. PostgreSQL is the target for concurrent writes. The migration applied on both. SQLite passed 25 tests with the PostgreSQL concurrency test skipped. PostgreSQL 18.6 passed all 26 tests, including the concurrent retry. The contract checks found the same status, headers, and body for 63 sampled HTTP requests.

See the [models](../api/models.py), [creation function](../api/orders.py), and [tests](../api/test_orders.py).

## DEC-016 — Require payment before acceptance

**24 December 2026.** Abdus asked to record payments and enforce `PLACED → ACCEPTED` in the order functions. Codex added the payment event table, the payment timestamp, and the acceptance check. The HTTP views still return fixtures.

A matching event records the first payment time. A retry with the same provider event ID returns the existing event, and a new event ID preserves the first timestamp. Keep payment separate from order status so the restaurant can decide when to accept a paid order.

Both functions lock the order row in PostgreSQL before making changes. Payment recording updates the event and timestamp in one transaction. Acceptance checks the restaurant, current status, and payment timestamp while holding that same lock. A database constraint also prevents an unpaid order from being written as accepted.

The new migration preserved an existing `PLACED` order in PostgreSQL. All 35 tests passed there. SQLite passed 34 with the PostgreSQL concurrency test skipped. The 63 sampled HTTP responses matched the previous skeleton. [Order functions](../api/orders.py) · [Tests](../api/test_orders.py)

## DEC-017 — Save dispatch work when an order is ready

**24 December 2026.** Abdus asked for the `ACCEPTED → READY` transition and a dispatch job saved in the same transaction. Codex added the job model and the order function. The views still return fixtures.

The owning restaurant can mark an accepted order ready. The function locks the order and writes both the status and the job before committing. The order ID is the job's primary key, and `run_after` makes the new job due immediately. Storing the job here avoids a gap between the order becoming ready and work being recorded for the future worker.

The tests cover a successful transition, a wrong-restaurant attempt, skipped acceptance, repeated requests, and rollback on a conflicting job insert. PostgreSQL passed all 40 tests. SQLite passed 39 and skipped the PostgreSQL concurrency test. An existing accepted order survived the migration and produced one job when marked ready. [Transition function](../api/orders.py) · [Tests](../api/test_orders.py)

## DEC-018 — Finish the evaluator flows

**24 December 2026.** Abdus asked Codex to finish the mandatory features in small, tested local commits and add a simple frontend. He kept publishing and scheduling for review. Codex implemented the following choices.

- Use PyJWT and Django accounts, with authorization based on the current account role and the resource owner. The evaluation hook creates real accounts and starts riders at the supplied coordinates.
- Accept the order total as the agreed simulation price and verify the provider signature against the raw body before recording payments. Reject duplicate event IDs and signatures outside a five-minute window.
- Keep dispatch in PostgreSQL and a separate management command. Query fresh rider locations by latitude and timestamp, then measure exact candidate distance. Use 5 km, 5-second retries, and the brief's 30-second offer window and 60-second offline cutoff. PostgreSQL row locks and uniqueness protect capacity and assignment. A separate broker or location service would add another system to run for this submission.
- Stream committed snapshots and a simple distance-based ETA. Use a single HTML testing page with browser JavaScript. Keep support answers in Python so model-produced text cannot invent order states. With an OpenAI key the model chooses the tool, and the local fallback selects from the same tools.

The PostgreSQL suite passed all 42 tests, including simultaneous rider acceptance. A local HTTP run with a separate worker completed 300 deliveries for 100 riders in 49.83 seconds with zero double assignments. A Chrome run exercised actor setup, payment, pickup, changing location, delivery, and support. The model tool-call exchange was tested with a mocked upstream response. [Requirement checks](REQUIREMENTS.md)

The first PostgreSQL run of the new streaming test exposed a test cleanup problem. Closing the response directly bypassed Django's test-client cleanup path. The test now consumes the terminal event and lets that path finish the stream. A successful rerun covered the complete PostgreSQL suite.

---

# Instructions for maintaining this log

Treat this document as a living engineering record, not merely submission documentation to be written retrospectively.

For every significant decision:

1. Record the date and decision identifier.
2. Attribute the decision to Abdus, the assistant, or a joint discussion.
3. Describe the problem or constraint motivating it.
4. Record alternatives considered and why they were rejected.
5. Explain the trade-offs and foreseeable limitations.
6. Distinguish assumptions, proposed decisions and experimentally verified conclusions.
7. Reference relevant implementation files, commits, tests or benchmark results when available.

Do not retroactively attribute your own architectural decisions or reasoning to Abdus.

Preserve significant failed experiments and superseded decisions. If a decision changes, record what superseded it and why rather than silently rewriting history.

Maintain a separate requirements checklist and record benchmark results as actual measurements become available. Never fabricate test results, performance figures or implementation claims.

Update this log during each meaningful development iteration, and include the corresponding changes in the relevant Git commit.

The eventual purpose is to demonstrate how the system was designed, built, evaluated and refined, and to prepare Abdus to defend its architecture during the competition walkthrough.
