"""OpenAPI 3.0 contract, served at /docs and /openapi.json."""
from django.http import JsonResponse

from .views import LOCATION_REQUESTS_PER_MINUTE, ORDER_STATUSES, SUPPORT_REQUESTS_PER_MINUTE, method_not_allowed


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def obj(properties, required=()):
    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return schema


def arr(items):
    return {"type": "array", "items": items}


def response(schema, description="Successful response"):
    return {"description": description, "content": {"application/json": {"schema": schema}}}


def param(name, location="path", description=""):
    return {
        "name": name, "in": location, "required": True,
        "description": description, "schema": TEXT,
    }


def operation(
    summary, schema, *, roles=(), params=(), body=None, status=200,
    optional_body=False, description="", media_type="application/json",
):
    result = {
        "summary": summary,
        "description": description,
        "x-roles": list(roles),
        "security": [{"bearerAuth": []}] if roles else [],
        "parameters": list(params),
        "responses": {
            str(status): {
                "description": "Successful response",
                "content": {media_type: {"schema": schema}},
            },
            "400": response(ref("Error"), "Invalid input"),
            "405": response(ref("Error"), "HTTP method not allowed"),
        },
    }
    if body is not None:
        result["requestBody"] = {
            "required": not optional_body,
            "content": {"application/json": {"schema": body}},
        }
    return result


STRING = {"type": "string"}
NUMBER = {"type": "number"}
BOOL = {"type": "boolean"}
STATUS = {"type": "string", "enum": list(ORDER_STATUSES)}
ID = {"type": "string", "minLength": 1}
TEXT = {"type": "string", "pattern": r"\S"}
MONEY = {"type": "number", "minimum": 0, "maximum": 10**12}
NONNEGATIVE_INTEGER = {"type": "integer", "minimum": 0}
COUNT = NONNEGATIVE_INTEGER | {"maximum": 10000}
CAPACITY = {"type": "integer", "minimum": 1}
RESOURCE_ID = param("id")
OFFER_ID = param("offerId")

SCHEMAS = {
    "Error": obj({"error": obj({"code": STRING, "message": STRING}, ("code", "message"))}, ("error",)),
    "Location": obj({
        "lat": {"type": "number", "minimum": -90, "maximum": 90},
        "lng": {"type": "number", "minimum": -180, "maximum": 180},
    }, ("lat", "lng")),
    "Order": obj({"id": ID, "status": STATUS, "total": MONEY, "paid": BOOL}, ("id", "status", "total")),
    "Offer": obj({"offer_id": ID, "order_id": ID}, ("offer_id", "order_id")),
    "Actor": obj({"id": ID, "token": STRING}, ("id", "token")),
    "RiderActor": obj({"id": ID, "token": STRING, "capacity": CAPACITY}, ("id", "token", "capacity")),
    "CreateOrder": obj({"restaurant_id": ID, "total": MONEY, "delivery_location": ref("Location")},
                       ("restaurant_id", "total")),
    "TrackingEvent": obj({
        "id": ID, "status": STATUS, "total": MONEY,
        "rider_location": obj({"lat": NUMBER, "lng": NUMBER}) | {"nullable": True},
        "eta_seconds": {"type": "integer", "minimum": 0, "nullable": True},
    }, ("id", "status", "total", "rider_location", "eta_seconds")),
    "PaymentEvent": obj({
        "id": ID,
        "type": {"type": "string", "enum": ["payment.succeeded"]},
        "data": obj({"order_id": TEXT, "amount": MONEY}, ("order_id", "amount")),
    }, ("id", "type", "data")),
    "ActorRequest": obj({
        "riders": COUNT, "restaurants": COUNT, "customers": COUNT,
        "near": ref("Location"), "rider_capacity": CAPACITY,
    }, ("riders", "restaurants", "customers", "near", "rider_capacity")),
    "ActorResponse": obj({
        "riders": arr(ref("RiderActor")),
        "restaurants": arr(ref("Actor")),
        "customers": arr(ref("Actor")),
    }, ("riders", "restaurants", "customers")),
}

PATHS = {
    "/docs": {"get": operation("Read OpenAPI documentation", {"type": "object"})},
    "/api/health": {"get": operation("Health", obj({"status": STRING}))},
    "/api/admin/dispatch": {"get": operation(
        "Read dispatch summary",
        obj({field: NONNEGATIVE_INTEGER for field in ("waiting_orders", "expired_offers", "offline_riders")}),
        roles=("admin",),
    )},
    "/api/token": {"post": operation(
        "Sign in with a Django account", obj({"id": ID, "role": STRING, "token": STRING}),
        body=obj({"username": TEXT, "password": TEXT}, ("username", "password")),
    )},
    "/api/orders": {"post": operation(
        "Create an order", ref("Order"), roles=("customer",),
        params=(param("Idempotency-Key", "header", "Client-generated request key"),),
        body=ref("CreateOrder"), status=201,
        description="Places an order. Repeating the same customer key and details returns the saved order.",
    )},
    "/api/orders/{id}": {"get": operation(
        "Read an order", ref("Order"),
        roles=("customer", "restaurant", "rider", "admin"), params=(RESOURCE_ID,),
        description="Reads an order visible to the authenticated account.",
    )},
    "/api/orders/{id}/status": {"post": operation(
        "Change order status", ref("Order"), roles=("restaurant", "rider", "customer", "admin"),
        params=(RESOURCE_ID,), body=obj({"status": STATUS}, ("status",)),
        description="Validates the requested transition and the authenticated actor.",
    )},
    "/api/riders/{id}/location": {"post": operation(
        "Ingest rider location", obj({"rider_id": ID, "lat": NUMBER, "lng": NUMBER, "online": BOOL}),
        roles=("rider",), params=(RESOURCE_ID,), body=ref("Location"),
        description=f"Accepts up to {LOCATION_REQUESTS_PER_MINUTE} updates per minute per rider.",
    )},
    "/api/riders/{id}/offers": {"get": operation(
        "Read rider offers", obj({"offers": arr(ref("Offer"))}, ("offers",)),
        roles=("rider",), params=(RESOURCE_ID,),
    )},
    "/api/riders/{id}/offers/{offerId}/accept": {"post": operation(
        "Accept a dispatch offer", obj({"offer_id": ID, "order_id": ID, "rider_id": ID, "status": STRING}),
        roles=("rider",), params=(RESOURCE_ID, OFFER_ID),
        body={"type": "object"}, optional_body=True,
        description="Checks deadline, assignment and rider capacity in one transaction.",
    )},
    "/api/orders/{id}/track": {"get": operation(
        "Subscribe to order tracking (SSE)", STRING, roles=("customer",),
        params=(RESOURCE_ID,), media_type="text/event-stream",
        description="Streams status, fresh rider location, and the current ETA to the owning customer.",
    )},
    "/api/payments/webhook": {"post": operation(
        "Receive payment webhook", obj({"id": ID, "processed": BOOL, "message": STRING}),
        params=(param("X-Signature", "header", "t=<unix seconds>,v1=<hex HMAC-SHA256>"),),
        body=ref("PaymentEvent"),
        description="Verifies the signature over the exact request body and rejects duplicate provider events.",
    )},
    "/api/support/ask": {"post": operation(
        "Ask about an order", obj({
            "order_id": ID, "answer": STRING, "delay_reason": {"type": "string", "nullable": True},
            "tool_calls": arr({"type": "object"}),
        }),
        roles=("customer", "admin"), body=obj({"order_id": TEXT, "question": TEXT}, ("order_id", "question")),
        description=(
            "Selects an order tool and answers using the stored order. "
            f"Accepts up to {SUPPORT_REQUESTS_PER_MINUTE} questions per minute per account."
        ),
    )},
    "/api/eval/actors": {"post": operation(
        "Create evaluation actors", ref("ActorResponse"), body=ref("ActorRequest"),
        description="Enabled only by EVAL_ENABLED. Creates accounts and returns bearer tokens.",
    )},
}

PATHS["/api/orders"]["post"]["responses"]["201"]["headers"] = {
    "Location": {"description": "Order resource path", "schema": STRING},
}
PATHS["/api/orders"]["post"]["responses"]["200"] = response(ref("Order"), "Matching idempotent request")
PATHS["/api/orders"]["post"]["responses"]["409"] = response(ref("Error"), "Conflicting idempotency key")
PATHS["/api/payments/webhook"]["post"]["responses"]["401"] = response(ref("Error"), "Invalid or stale signature")
PATHS["/api/payments/webhook"]["post"]["responses"]["409"] = response(ref("Error"), "Duplicate or conflicting event")
PATHS["/api/eval/actors"]["post"]["responses"]["404"] = response(ref("Error"), "Evaluation hook disabled")
for route in ("/api/riders/{id}/location", "/api/support/ask"):
    PATHS[route]["post"]["responses"]["429"] = {
        **response(ref("Error"), "Account rate limit reached"),
        "headers": {
            "Retry-After": {
                "description": "Seconds until the next minute starts",
                "schema": {"type": "integer", "minimum": 1, "maximum": 60},
            },
        },
    }

OPENAPI = {
    "openapi": "3.0.3",
    "info": {
        "title": "Tomato API",
        "version": "0.1.0",
        "description": "Food-delivery backend for India AI Open Round 2.",
    },
    "paths": PATHS,
    "components": {
        "schemas": SCHEMAS,
        "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
    },
}


def openapi(request):
    """GET /docs and /openapi.json serve the same API schema."""
    if request.method != "GET":
        return method_not_allowed("GET")
    return JsonResponse(OPENAPI)
