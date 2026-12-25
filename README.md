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

The test page can also sign in to a provisioned Django account. Bearer tokens and the mock payment secret stay in the page. Use localhost or HTTPS for browser payment signing.

For an ops account, create a Django user and set its API role to `ADMIN` in the Django shell. The evaluator hook creates customer, restaurant, and rider accounts.

## Deploy

Use a PostgreSQL database and one shared set of database environment variables for both processes. Set a long private `DJANGO_SECRET_KEY`, the public hostname in `DJANGO_ALLOWED_HOSTS`, and the organizer-provided `PAYMENT_WEBHOOK_SECRET` in the deployment environment. Enable the evaluator hook for the evaluation run. Use HTTPS and keep debug off on the public deployment.

Run `python manage.py migrate` once for the release. Run the web process and worker from the same checkout:

```text
python -m uvicorn tomato.asgi:application --host 0.0.0.0 --port 8000
python manage.py run_dispatch
```

The proxy should stream responses without buffering. With the production variables configured, check `/api/health`, `/docs`, and the test page from a fresh browser session.

Set `OPENAI_API_KEY` to let the configured OpenAI model choose the support tool. Without the key, wording in the question selects the same database-backed tools locally. Answers in both modes are formatted by the app from saved order data. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

## Where to look

- [API views](api/views.py) contain the HTTP handlers.
- [Models](api/models.py) and [orders](api/orders.py) contain the data and order rules.
- [Dispatch](api/dispatch.py) chooses riders and accepts offers. The [management command](api/management/commands/run_dispatch.py) runs it outside HTTP.
- [Tracking](api/tracking.py), [support](api/support.py), and the [test page](api/templates/workbench.html) contain their respective user flows.

[API contract](docs/CONTRACT.md) · [Order design](docs/ORDER_DESIGN.md) · [Requirements checklist](docs/REQUIREMENTS.md) · [Decision log](docs/DECISIONS.md)
