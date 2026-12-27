# Tomato

Tomato is a food-delivery backend for the India AI Open Round 2 challenge. The Django app serves the API and a small test page. A separate process handles dispatch.

## Try a delivery on Railway

Open the [live test page](https://preview-6cab0b7e187b4012.up.railway.app/) and have the organizer-provided mock payment webhook secret handy.

1. Click **Create test actors**, then **Place order**. You can leave the total and delivery coordinates at their defaults.
2. In **Mock payment**, enter the webhook secret and click **Sign and send payment**.
3. In **Order**, click **Accept order**, then **Mark ready**.
4. In **Rider**, click **Send location** and **Refresh offers**. If the offer list is empty, wait a few seconds and refresh it again. Select the offer for your order and click **Accept offer**.
5. Click **Picked up**, then **Start tracking**. Set the rider latitude to `28.625` and longitude to `77.213`, then click **Send location** again to see the ETA drop.
6. Click **Delivered**. Tracking should show `DELIVERED` with an ETA of zero. Click **Ask support** to confirm the status.

## Reviewer access and test logins

Click **Create test actors** on the Railway test page. It creates a customer, a restaurant, and a rider, then signs all three into the page for that session. For API testing, call `POST /api/eval/actors` and pass the returned JWT as `Authorization: Bearer <token>`. See the [evaluator request example](ARCHITECTURE.md#evaluator-actors).

The evaluator hook is enabled on Railway. For a local admin account, see [Try the dispatch summary](#try-the-dispatch-summary).

## Run on Windows

Use Python 3.14. SQLite is the default for a single local demo. Use PostgreSQL for concurrent dispatch and load checks.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe -m uvicorn tomato.asgi:application
```

Start the worker in a second terminal with the same database environment.

```powershell
.\.venv\Scripts\python.exe manage.py run_dispatch
```

Open the [local test page](http://127.0.0.1:8000/) or [OpenAPI JSON](http://127.0.0.1:8000/docs).

## Try a delivery locally

Set these in the API terminal before starting the server. Use your own local test secret.

```powershell
$env:EVAL_ENABLED = 'true'
$env:PAYMENT_WEBHOOK_SECRET = 'your-local-test-secret'
```

The app reads the process environment. [.env.example](.env.example) lists the available settings.

Follow the [Railway walkthrough](#try-a-delivery-on-railway) on the local test page and enter your local webhook secret in step 2.

Use localhost or HTTPS for browser payment signing.

## Feature status

| Feature | Status |
| --- | --- |
| M1 · JWT roles, ownership and validation | Implemented and covered by API tests. |
| M2 · Order lifecycle, cancellation and idempotency | Implemented. A live retry returned the original order. |
| M3 · Rider location and offline detection | Implemented. Tests cover stale locations and riders outside the dispatch radius. |
| M4 · Async dispatch, offer expiry and rider capacity | Implemented. PostgreSQL tests cover concurrent acceptance and expired offers. Local runs delivered 300 orders with 100 riders in about 50 seconds, with zero double assignments. |
| M5 · Live tracking and ETA | Verified on Railway from pickup through delivery, including a rider location update. |
| M6 · Signed mock payments | Verified on Railway. Tests cover invalid or expired signatures, replayed events, and the requirement to pay before acceptance. |
| M7 · Support and delay reasons | The database-backed fallback works on Railway. The OpenAI tool-selection path is covered by a mocked test and still needs a live run with an API key. |
| Bonus · Batch two orders on one route | Tested locally with the worker and the two-order browser demo. |
| Bonus · Rate limiting | Tested locally. Extra location or support requests get HTTP 429 and `Retry-After`. |
| Admin dispatch summary | Tested locally. Shows waiting orders, expired offers, and offline riders. |
| Moving-rider simulator | Delivered 200 orders with 100 moving riders in a local PostgreSQL run. |

Try the new features with the local checkout. The Railway link serves the earlier release. See [what the tests cover](ARCHITECTURE.md#verification-and-operating-limits).

## Try route batching

When the flag is on, the worker can offer a second order to a rider who already accepted an order from the same restaurant and has yet to pick it up. The drop-offs must be within 500 metres of each other. The rider can be at most 250 metres farther from the restaurant than the nearest available rider. Each order keeps its own offer, expiry, and delivery status.

1. Set `ROUTE_BATCHING_ENABLED=true` in both the web and worker terminals before running them. Keep `EVAL_ENABLED=true` in the web terminal.
2. Open the local test page and enter your local webhook secret under **Mock payment**.
3. Click **Run two-order demo**. The page creates two compatible orders and should show `same_rider: true` and two `DELIVERED` statuses.

## Try rate limiting

Each rider can send 60 location updates per minute, and each account can send 20 support questions per minute. The local tests demonstrate HTTP 429 and confirm that the account can continue when the next minute starts.

```powershell
.\.venv\Scripts\python.exe manage.py test api.tests.ActorTests.test_location_rate_limit_is_per_rider_and_resets api.tests.OrderApiTests.test_support_rate_limit_prevents_extra_tool_calls
```

## Try the dispatch summary

Create a local reviewer account and give it the `ADMIN` API role.

```powershell
.\.venv\Scripts\python.exe manage.py createsuperuser --username review-admin
.\.venv\Scripts\python.exe manage.py shell -c "from api.models import User; User.objects.filter(username='review-admin').update(role=User.Role.ADMIN)"
```

Sign in as `review-admin` on the local test page and click **Refresh dispatch summary**. The same counts are available at `GET /api/admin/dispatch` with an admin token.

## Run the moving-rider simulator

Start the web app and dispatch worker against a local PostgreSQL test database. Enable the evaluator hook on the web app and use the same mock payment secret in the simulator terminal.

```powershell
$env:PAYMENT_WEBHOOK_SECRET = 'your-local-test-secret'
.\.venv\Scripts\python.exe scripts/simulate_deliveries.py
```

The simulator uses `http://127.0.0.1:8000` by default. For a smaller run, add `--orders 10 --riders 5`. The script leaves synthetic orders and actors in the test database.

The full local run with batching enabled delivered **200 of 200 orders in 73.83 seconds** with **100 riders**, **300 location updates**, and **zero observed double assignments**. From marking ready to the rider accepting, the median was 18.64 seconds and the maximum was 50.54 seconds.

## AI usage log

I chose to start with the evaluator API and add order creation, payment, and dispatch in stages. I specified that marking an order ready and saving its dispatch job must happen together. I also chose the features to show in the walkthrough and required a full test delivery over the public URL.

I used Codex to explore design options, write and test the code, and set up Railway. I claimed the VM under my account. The [contributions file](docs/CONTRIBUTIONS.md) explains my decisions, where Codex helped, and how the app uses OpenAI.

## Deploy

Use a PostgreSQL database and one shared set of database environment variables for both processes. Set a long private `DJANGO_SECRET_KEY`, the public hostname in `DJANGO_ALLOWED_HOSTS`, and the organizer-provided `PAYMENT_WEBHOOK_SECRET` in the deployment environment. Enable the evaluator hook for the evaluation run. Use HTTPS and keep debug off on the public deployment.

Run `python manage.py migrate` once for the release. Run the web process and worker from the same checkout:

```text
python -m uvicorn tomato.asgi:application --host 0.0.0.0 --port 8000
python manage.py run_dispatch
```

The proxy should stream responses without buffering. With the production variables configured, check `/api/health`, `/docs`, and the test page from a fresh browser session.

Set `OPENAI_API_KEY` to let the configured OpenAI model choose the support tool. Without the key, wording in the question selects the same database-backed tools. Answers in both modes are formatted by the app from saved order data. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

## Project docs

- [Architecture and API call flow](ARCHITECTURE.md) shows how requests, orders, and the worker fit together.
- [Contributions and AI use](docs/CONTRIBUTIONS.md) describes my decisions and where Codex helped.
- [Decision timeline](docs/DECISION_TIMELINE.md) links those choices to the commits.
