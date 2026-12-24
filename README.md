# Tomato

Tomato is the food-delivery backend for the India AI Open Round 2 challenge. This iteration wires all ten required API endpoints through plain Django. Routes return deterministic fixtures, validate basic input, and include `X-Tomato-Mode: stub`.

## Run on Windows

Use Python 3.14 with Django 5.2. [Django's Python compatibility table](https://docs.djangoproject.com/en/5.2/faq/install/#what-python-version-can-i-use-with-django)

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe manage.py runserver
```

After starting the server, open [OpenAPI JSON](http://127.0.0.1:8000/docs) or call the routes from a second terminal.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/orders -Method Post `
  -Headers @{'Idempotency-Key' = 'demo-1'} -ContentType 'application/json' `
  -Body '{"total":250}'

curl.exe -N http://127.0.0.1:8000/api/orders/order-demo/track
```

Set `$env:EVAL_ENABLED = 'true'` in the server terminal before starting it to enable actor fixtures. See [environment variables](.env.example) for the available settings. Django reads them from the process environment.

## API

| Method | Path |
|---|---|
| POST | `/api/orders` |
| GET | `/api/orders/:id` |
| POST | `/api/orders/:id/status` |
| GET | `/api/orders/:id/track` |
| POST | `/api/riders/:id/location` |
| GET | `/api/riders/:id/offers` |
| POST | `/api/riders/:id/offers/:offerId/accept` |
| POST | `/api/eval/actors` |
| POST | `/api/payments/webhook` |
| POST | `/api/support/ask` |
| GET | `/docs` |

The stub views live in [api/views.py](api/views.py), and the routes are in [tomato/urls.py](tomato/urls.py). Tracking sends one sample SSE event and closes. The HTTP routes still serve fixtures.

## Order creation

The first migration creates tables for users, restaurants, and orders. [api/orders.py](api/orders.py) creates a `PLACED` order for a customer and returns the same order when the customer retries with the same key and order details. The tests call this function directly.

The same file records a payment event after verification and lets the order's restaurant accept a paid `PLACED` order. Marking an accepted order ready saves a due dispatch job in the same transaction. These functions currently run through the tests. The webhook and status routes still return fixtures, and the dispatch worker is pending.

Local development uses SQLite by default. To run on PostgreSQL, set the `POSTGRES_*` values from [.env.example](.env.example) for a database and role you created, then run `migrate` and `test` again. The test role needs permission to create Django's separate test database. The concurrent retry test runs on PostgreSQL.

[API conventions](docs/CONTRACT.md) · [Proposed order model](docs/ORDER_DESIGN.md) · [Requirements checklist](docs/REQUIREMENTS.md) · [Engineering decisions](docs/DECISIONS.md)
