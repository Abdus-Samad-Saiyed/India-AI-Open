"""Temporary responses for the Tomato API."""

import json
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse


STUB_HEADERS = {"X-Tomato-Mode": "stub"}
ORDER_STATUSES = ("PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED")
DEMO_TOTAL = 250
DEMO_ORDER_ID = "order-demo"


def stub_response(data, status=200, headers=None):
    return JsonResponse(data, status=status, headers={**(headers or {}), **STUB_HEADERS})


def error_response(message, *, code="INVALID_REQUEST", status=400, headers=None):
    return stub_response({"error": {"code": code, "message": message}}, status, headers)


def method_not_allowed(method):
    return error_response(
        f"Use {method} for this endpoint.",
        code="METHOD_NOT_ALLOWED", status=405, headers={"Allow": method},
    )


def reject_json_constant(value):
    raise ValueError(f"Invalid JSON number: {value}.")


def read_json(request, *, optional=False):
    body = request.body
    if optional and not body:
        return {}, None
    try:
        data = json.loads(body, parse_constant=reject_json_constant)
    except ValueError:
        return None, "Expected a valid JSON object."
    if not isinstance(data, dict):
        return None, "Expected a JSON object."
    return data, None


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def number_in_range(value, minimum, maximum):
    return type(value) in (int, float) and minimum <= value <= maximum


def location_error(data):
    if not isinstance(data, dict):
        return "Location must be an object."
    for name, limit in (("lat", 90), ("lng", 180)):
        if not number_in_range(data.get(name), -limit, limit):
            return f"{name} must be a number between {-limit} and {limit}."
    return None


def order_fixture(order_id, status="PLACED", total=DEMO_TOTAL):
    return {"id": order_id, "status": status, "total": total}


def health(request):
    if request.method != "GET":
        return method_not_allowed("GET")
    return stub_response({"status": "ok", "mode": "stub"})


def create_order(request):
    if request.method != "POST":
        return method_not_allowed("POST")
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        return error_response("Idempotency-Key header is required.")
    body, error = read_json(request)
    if error:
        return error_response(error)
    total = body.get("total", DEMO_TOTAL)
    if not number_in_range(total, 0, 10**12):
        return error_response("total must be a non-negative finite number up to 10^12.")

    # Derive a repeatable fixture ID without storing the order.
    order_id = str(uuid5(NAMESPACE_URL, "tomato-stub:" + key))
    return stub_response(
        order_fixture(order_id, total=total),
        status=201,
        headers={"Location": f"/api/orders/{order_id}"},
    )


def get_order(request, order_id):
    if request.method != "GET":
        return method_not_allowed("GET")
    return stub_response(order_fixture(order_id))


def update_status(request, order_id):
    if request.method != "POST":
        return method_not_allowed("POST")
    body, error = read_json(request)
    if error:
        return error_response(error)
    status = body.get("status")
    if not has_text(status):
        return error_response("status must be a non-empty string.")
    if status not in ORDER_STATUSES:
        return error_response("Unknown order status.")
    return stub_response(order_fixture(order_id, status=status))


def track_order(request, order_id):
    if request.method != "GET":
        return method_not_allowed("GET")
    event = order_fixture(order_id, status="READY")
    event["rider_location"] = {"lat": 28.6139, "lng": 77.2090}
    event["eta_seconds"] = 600
    body = f"event: tracking\ndata: {json.dumps(event)}\n\n"
    return StreamingHttpResponse(
        (body,),
        content_type="text/event-stream",
        headers={"Cache-Control": "no-cache", **STUB_HEADERS},
    )


def update_location(request, rider_id):
    if request.method != "POST":
        return method_not_allowed("POST")
    body, error = read_json(request)
    if error:
        return error_response(error)
    error = location_error(body)
    if error:
        return error_response(error)
    return stub_response({
        "rider_id": rider_id, "lat": body["lat"], "lng": body["lng"], "online": True,
    })


def list_offers(request, rider_id):
    if request.method != "GET":
        return method_not_allowed("GET")
    return stub_response({"offers": [{"offer_id": "offer-demo", "order_id": DEMO_ORDER_ID}]})


def accept_offer(request, rider_id, offer_id):
    if request.method != "POST":
        return method_not_allowed("POST")
    _, error = read_json(request, optional=True)
    if error:
        return error_response(error)
    return stub_response({
        "offer_id": offer_id,
        "order_id": DEMO_ORDER_ID,
        "rider_id": rider_id,
        "status": "ACCEPTED",
    })


def payment_webhook(request):
    if request.method != "POST":
        return method_not_allowed("POST")
    if not request.headers.get("X-Signature", "").strip():
        return error_response("X-Signature header is required.")
    event, error = read_json(request)
    if error:
        return error_response(error)
    event_id = event.get("id")
    if not has_text(event_id):
        return error_response("id must be a non-empty string.")
    if event.get("type") != "payment.succeeded":
        return error_response("Unsupported event type.")
    data = event.get("data")
    if not isinstance(data, dict):
        return error_response("data must be an object.")
    if not has_text(data.get("order_id")):
        return error_response("order_id must be a non-empty string.")
    if not number_in_range(data.get("amount"), 0, 10**12):
        return error_response("data.amount must be a non-negative finite number up to 10^12.")
    return stub_response({
        "id": event_id,
        "processed": False,
        "message": "Stub acknowledgement. Signature verification is pending.",
    })


def ask_support(request):
    if request.method != "POST":
        return method_not_allowed("POST")
    body, error = read_json(request)
    if error:
        return error_response(error)
    order_id = body.get("order_id")
    if not has_text(order_id):
        return error_response("order_id must be a non-empty string.")
    if not has_text(body.get("question")):
        return error_response("question must be a non-empty string.")
    return stub_response({
        "order_id": order_id,
        "answer": "Support is not connected to real order data in this prototype.",
        "delay_reason": None,
        "tool_calls": [],
    })


def create_actors(request):
    if request.method != "POST":
        return method_not_allowed("POST")
    if not settings.EVAL_ENABLED:
        return error_response("Endpoint not found.", code="NOT_FOUND", status=404)

    body, error = read_json(request)
    if error:
        return error_response(error)
    roles = ("riders", "restaurants", "customers")
    counts = {}
    for role in roles:
        count = body.get(role)
        if type(count) is not int or not 0 <= count <= 10000:
            return error_response(f"{role} must be an integer between 0 and 10000.")
        counts[role] = count
    capacity = body.get("rider_capacity")
    if type(capacity) is not int or capacity < 1:
        return error_response("rider_capacity must be an integer >= 1.")
    error = location_error(body.get("near"))
    if error:
        return error_response(error)

    actors = {}
    for role in roles:
        fixtures = []
        for number in range(1, counts[role] + 1):
            actor_id = f"{role.removesuffix('s')}-{number}"
            actor = {"id": actor_id, "token": f"stub-{actor_id}"}
            if role == "riders":
                actor["capacity"] = capacity
            fixtures.append(actor)
        actors[role] = fixtures

    return stub_response(actors)
