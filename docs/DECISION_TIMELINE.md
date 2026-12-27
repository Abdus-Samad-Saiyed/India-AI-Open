# Tomato decision timeline

I’ve grouped my decisions and Codex’s work by the commit where each change landed. Times are Git author times in IST. See [Contributions and AI use](../CONTRIBUTIONS.md) for my role and [Architecture](../ARCHITECTURE.md) for the technical decisions.

I started with the evaluator’s fixed routes and wrote down assumptions for inputs the brief left open. Each stage had to stay runnable and testable before I moved on.

## 24 December 2026 · Core implementation

| Time | Commit | Decision and implementation |
| --- | --- | --- |
| 12:06:24 | [13712c2] · Start the Tomato API | I chose the backend track and asked to start with dummy responses so the evaluator routes could be checked first. I adopted Django after discussing it with Codex and asked to remove custom decorators. Codex recommended a single Django project, a separate worker, and SSE for tracking. It built the skeleton, OpenAPI docs, and evaluator flag. |
| 12:25:59 | [3ed1652] · Add order models and idempotency | I put order models, migrations, and safe retries first, while the endpoints still returned dummy responses. Codex added the models, decimal totals, and a unique customer and idempotency-key pair. SQLite supports local setup and PostgreSQL supports concurrent writes. |
| 12:29:52 | [d70e1a7] · Require payment before accepting orders | I asked to enforce payment before `PLACED → ACCEPTED` and test the rule before wiring the webhook. Codex kept the first payment timestamp, added a unique provider event ID, and enforced the rule in the order logic and database. |
| 12:41:46 | [1fddc28] · Queue dispatch when an order is ready | **I specified that marking an order ready and saving its dispatch job must happen in the same transaction.** Codex used the order ID as the job’s primary key and tested that a failed job insert rolls back the status change. |
| 12:43:52 | [f6fe538] · Give actors accounts and tokens | I called out the brief’s requirement to create real test accounts behind a flag. Codex added the Django roles, JWTs, rider and restaurant profiles, and a table for each rider’s latest location. |
| 12:45:47 | [99e56f2] · Put real orders behind the API | Codex connected the order endpoints to the database and checked access by role and ownership. A retry compares the restaurant, total, and optional drop-off with the saved order. |
| 12:46:35 | [b915769] · Check signed payments | The brief set the payload and signature format. Codex verified the timestamp and signature, checked the amount against the order, and returned HTTP 409 on duplicate events. |
| 12:49:42 | [1641ea9] · Send orders to nearby riders | The brief required a separate worker, a 30-second offer window, rider capacity, and a 60-second offline cutoff. Codex used PostgreSQL for the queue, indexed the latest locations, and used distance to select a rider within 5 km. Row locks and an offer constraint protect assignments and capacity. |
| 12:51:16 | [5e7180d] · Show the rider moving live | Codex built a customer-only tracking stream from saved order and rider data. The ETA uses straight-line distance, a route factor, an assumed speed, and a pickup allowance. |
| 12:53:07 | [74c7e5a] · Answer support from real orders | I wanted support answers tied to saved orders. Codex implemented two named tools, a model that can select between them when configured, and a built-in fallback. Python formats the answer from the order data. |
| 12:55:28 | [0bc739f] · Add a page to try deliveries | I asked for a simple page to test deliveries. Codex built one Django template for test actors, orders, mock payments, dispatch, tracking, and support. |
| 13:02:54 | [ca94e49] · Close tracking streams cleanly | Codex fixed database connection cleanup during tracking and updated the PostgreSQL test to read the final event before closing the stream. |
| 13:04:07 | [0a6fac0] · Write down how to run Tomato | Codex documented setup, deployment, the API, and the order rules. It added Uvicorn for serving the app and immediate transactions for the local SQLite demo. |
| 22:58:53 | [bf6bb53] · Fix Pylance type errors | I reported the editor errors. Codex made JSON validation, user types, and tracking stream types explicit. |

## 25 December 2026 · Public walkthrough and extras

| Time | Commit | Decision and implementation |
| --- | --- | --- |
| 22:17:19 | [640b387] · Add live demo steps | I asked for the Railway link and a short walkthrough. Codex added the URL and six steps for a full delivery to the README. |
| 23:39:08 | [dcf7025] · Batch nearby deliveries | I wanted a dispatch bonus and approved the route batching Codex proposed. Codex implemented the option using one restaurant, two nearby drop-offs, and a rider who has room for both orders. |
| 23:39:16 | [45f707a] · Slow down repeated requests | I approved rate limiting as the second bonus. Codex added per-account limits for location updates and support requests, with HTTP 429 and `Retry-After` above the limit. |
| 23:39:56 | [9722fed] · Show dispatch counts for admins | I chose a small admin summary to make dispatch easier to inspect. Codex added an admin-only view with counts for waiting orders, expired offers, and offline riders. |
| 23:43:33 | [8213a8a] · Show two orders on one route | I chose a browser demo that shows whether the same rider can deliver both orders. Codex built it using the real API, signed payments, and two riders. |
| 23:44:06 | [254e5fa] · Simulate deliveries with moving riders | I chose a simulator so I would have a repeatable test to discuss in the walkthrough. Codex built it to run 200 orders and 100 moving riders by default and report completion, duplicate assignments, location updates, and assignment times. |

## 27 December 2026 · Code and docs for review

| Time | Commit | Decision and implementation |
| --- | --- | --- |
| 22:55:06 | [31cb18e] · Explain the request flow in code | I asked for short notes that help readers follow each API call. Codex documented the handlers and the main handoffs to the order, dispatch, and tracking code. |

I also asked to put the setup and demo instructions in the [README](../README.md) and combine the API and system design in the [architecture guide](../ARCHITECTURE.md).

[13712c2]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/13712c212e34ccb8b64991e232723a3a9eb34841f3a4df23f94b108598dba5b5
[3ed1652]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/3ed1652b87d2d50a7f910fd0eebea6fabd53ba906318684fec0a84a73fc7737a
[d70e1a7]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/d70e1a7bc1481b25d0b62194e6267dc68201571aada1666b1fba31a0c38a0db0
[1fddc28]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/1fddc287721f0025d8fb8ed46d83977cc1173d9bb75166e464714f72a927200a
[f6fe538]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/f6fe538c1261640c0bf2714b7fdcd256017423cb4de10c99c5eb52de9c99489b
[99e56f2]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/99e56f20751d61cd60262c0bad72a4b818f47ca01d0a7d3bf4bfa289fc04c840
[b915769]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/b915769b55d7900d5db7ea0e1ed9d34cfd5da9f820d8be372d2b00697648f8db
[1641ea9]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/1641ea90b2d5a4dd49a7d663ad3e8d7fe8a25098e061147fc7b7529bc47afd19
[5e7180d]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/5e7180d52789b0802222d9a99424c04e873438d82807712c6c59c1b9741346c9
[74c7e5a]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/74c7e5a0de07e36765c37f8c37feb8dc9b6c73d2e00b246f61af3d9784bd8f26
[0bc739f]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/0bc739f4748f95a892b5c2a53a09ae6b5b1e53fd5355e452241fcfd006e0a8d0
[ca94e49]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/ca94e49e96f6e8b2030095d183a5ff55baf6fe1b5216168d5266e0bbaf1c5cd3
[0a6fac0]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/0a6fac03a7861acbf875fc26b621b756d19d3e776f390efb2da4412f85a0840b
[bf6bb53]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/bf6bb532b590473c27611d100570f60fb3b7c0b3379c2d7814a5be44ccb6f873
[640b387]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/640b38733bbc074c13c4a96b4a951bc59bddc1ca93ae060eed3b7491126e06be
[dcf7025]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/dcf7025e6c8bb003a8d09b900d640bc36e81cba0d716b06202f4941427cb6fe8
[45f707a]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/45f707a8a5e64bad66eb6f33b439cd0f9cd733bb86a8655c84a271ef507a49d3
[9722fed]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/9722fedc8952bc74d80531dc96bce2f0c0e90d72bce5f187f896eec5416917c1
[8213a8a]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/8213a8a4de6a17842b7608d50ab8ab8440c79689ea4ffbf07fb2c1042d1e982c
[254e5fa]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/254e5faccf170d5c14bd36186eb52848d6e7b5eed7a408fdc5f6d20555bd1c74
[31cb18e]: https://github.com/Abdus-Samad-Saiyed/India-AI-Open/commit/31cb18e5d124ee228bcfa403cf68752d8ab2d17ed4c2feba8f9cadb12056b1c7
