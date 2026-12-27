"""Handlers selected by tomato.urls. They check requests and call the order or dispatch code."""

import hmac
import json
import re
from decimal import Decimal
from time import time
from typing import TypeGuard

from django.conf import settings
from django.contrib.auth import authenticate
from django.core.cache import cache
from django.core.handlers.asgi import ASGIRequest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Now
from django.http import HttpRequest, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.utils import timezone

from . import dispatch, orders
from .auth import issue_token, token_user
from .models import DispatchJob, Offer, Order, OrderStatus, Restaurant, Rider, RiderLocation, User
from .support import support_answer
from .tracking import async_tracking_stream, tracking_stream


ORDER_STATUSES = OrderStatus.values
LOCATION_REQUESTS_PER_MINUTE = 60
SUPPORT_REQUESTS_PER_MINUTE = 20


def error_response(message, *, code="INVALID_REQUEST", status=400, headers=None):
    return JsonResponse({"error": {"code": code, "message": message}}, status=status, headers=headers)


def rate_limit(scope, actor_id, limit):
    """Count valid requests for one actor and endpoint in the current minute."""
    minute, elapsed = divmod(int(time()), 60)
    key = f"tomato:rate:{scope}:{actor_id}:{minute}"
    if cache.add(key, 1, timeout=60):
        return None
    try:
        count = cache.incr(key)
    except ValueError:
        # The cache can evict a counter between add and incr.
        cache.add(key, 1, timeout=60)
        return None
    if count > limit:
        return error_response(
            "Too many requests. Try again in the next minute.",
            code="RATE_LIMITED", status=429, headers={"Retry-After": str(60 - elapsed)},
        )
    return None


def method_not_allowed(method):
    return error_response(
        f"Use {method} for this endpoint.",
        code="METHOD_NOT_ALLOWED", status=405, headers={"Allow": method},
    )


def api_user(request: HttpRequest, role: str | None = None) -> User | JsonResponse:
    """Get the active bearer-token account and check its role when required."""
    user = token_user(request)
    if user is None:
        return error_response(
            "A valid bearer token is required.", code="UNAUTHENTICATED", status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if role is not None and user.role != role:
        return error_response("This role cannot perform that action.", code="FORBIDDEN", status=403)
    return user


def rider_for_request(request: HttpRequest, rider_id: str) -> Rider | JsonResponse:
    """Get the rider profile only if it belongs to the signed-in rider."""
    user = api_user(request, User.Role.RIDER)
    if isinstance(user, JsonResponse):
        return user
    try:
        rider = Rider.objects.filter(pk=rider_id, owner=user).first()
    except ValidationError:
        rider = None
    if rider is None:
        return error_response("Rider not found.", code="NOT_FOUND", status=404)
    return rider


def login(request):
    """POST /api/token checks Django credentials and returns a JWT and actor ID."""
    if request.method != "POST":
        return method_not_allowed("POST")
    body = read_json(request)
    if isinstance(body, JsonResponse):
        return body
    username, password = body.get("username"), body.get("password")
    if not has_text(username) or not has_text(password) or len(username) > 150 or len(password) > 1024:
        return error_response("A valid username and password are required.")
    user = authenticate(request, username=username, password=password)
    if not isinstance(user, User):
        return error_response("Invalid credentials.", code="UNAUTHENTICATED", status=401)
    actor_id = user.pk
    if user.role == User.Role.RESTAURANT:
        actor_id = Restaurant.objects.filter(owner=user).values_list("pk", flat=True).first()
    elif user.role == User.Role.RIDER:
        actor_id = Rider.objects.filter(owner=user).values_list("pk", flat=True).first()
    if actor_id is None:
        return error_response("This account lacks a profile.", code="FORBIDDEN", status=403)
    return JsonResponse({"id": actor_id, "role": user.role, "token": issue_token(user)})


def reject_json_constant(value):
    raise ValueError(f"Invalid JSON number: {value}.")


def read_json(request: HttpRequest, *, optional: bool = False) -> dict[str, object] | JsonResponse:
    """Require a JSON object and reject NaN or Infinity before field validation."""
    body = request.body
    if optional and not body:
        return {}
    try:
        data = json.loads(body, parse_constant=reject_json_constant)
    except ValueError:
        return error_response("Expected a valid JSON object.")
    if not isinstance(data, dict):
        return error_response("Expected a JSON object.")
    return data


def has_text(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip()) and "\x00" not in value


def number_in_range(value: object, minimum: float, maximum: float) -> TypeGuard[int | float]:
    return (type(value) is int or type(value) is float) and minimum <= value <= maximum


def read_location(data: object) -> tuple[float, float] | JsonResponse:
    if not isinstance(data, dict):
        return error_response("Location must be an object.")
    lat, lng = data.get("lat"), data.get("lng")
    if not number_in_range(lat, -90, 90):
        return error_response("lat must be a number between -90 and 90.")
    if not number_in_range(lng, -180, 180):
        return error_response("lng must be a number between -180 and 180.")
    return lat, lng


def order_json(order):
    """Use the same order response for creation, reads, and state changes."""
    return {
        "id": str(order.pk), "status": order.status, "total": float(order.total),
        "paid": order.paid_at is not None,
    }


def visible_order(user, order_id):
    """Look up an order through the caller's role and relationship to it."""
    queryset = Order.objects.select_related("restaurant")
    if user.role == User.Role.CUSTOMER:
        queryset = queryset.filter(customer=user)
    elif user.role == User.Role.RESTAURANT:
        queryset = queryset.filter(restaurant__owner=user)
    elif user.role == User.Role.RIDER:
        queryset = queryset.filter(offers__rider__owner=user, offers__status=Offer.Status.ACCEPTED)
    elif user.role != User.Role.ADMIN:
        return None
    try:
        return queryset.filter(pk=order_id).first()
    except ValidationError:
        return None


def health(request):
    """GET /api/health reports that the web process can respond."""
    if request.method != "GET":
        return method_not_allowed("GET")
    return JsonResponse({"status": "ok"})


def workbench(request):
    """GET / renders the test page. The page's buttons call the JSON API."""
    if request.method != "GET":
        return method_not_allowed("GET")
    return render(request, "workbench.html", {
        "eval_enabled": settings.EVAL_ENABLED,
        "route_batching_enabled": settings.ROUTE_BATCHING_ENABLED,
    })


def dispatch_summary(request):
    """GET /api/admin/dispatch counts waiting orders, expired offers, and offline riders."""
    if request.method != "GET":
        return method_not_allowed("GET")
    user = api_user(request, User.Role.ADMIN)
    if isinstance(user, JsonResponse):
        return user

    now = timezone.now()
    return JsonResponse({
        "waiting_orders": DispatchJob.objects.filter(order__status=OrderStatus.READY).count(),
        "expired_offers": Offer.objects.filter(
            Q(status=Offer.Status.EXPIRED) | Q(status=Offer.Status.PENDING, expires_at__lte=now),
        ).count(),
        "offline_riders": Rider.objects.filter(owner__is_active=True).exclude(
            location__seen_at__gt=now - dispatch.OFFLINE_AFTER,
        ).count(),
    })


def create_order(request):
    """POST /api/orders validates a customer's request and passes its key to orders.create_order."""
    if request.method != "POST":
        return method_not_allowed("POST")
    user = api_user(request, User.Role.CUSTOMER)
    if isinstance(user, JsonResponse):
        return user
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        return error_response("Idempotency-Key header is required.")
    body = read_json(request)
    if isinstance(body, JsonResponse):
        return body
    total = body.get("total")
    if not number_in_range(total, 0, 10**12):
        return error_response("total must be a non-negative finite number up to 10^12.")
    restaurant_id = body.get("restaurant_id")
    if not has_text(restaurant_id):
        return error_response("restaurant_id is required.")
    try:
        restaurant = Restaurant.objects.filter(pk=restaurant_id, owner__is_active=True).first()
    except ValidationError:
        restaurant = None
    if restaurant is None:
        return error_response("Restaurant not found.", code="NOT_FOUND", status=404)
    delivery = None
    if "delivery_location" in body:
        delivery = read_location(body["delivery_location"])
        if isinstance(delivery, JsonResponse):
            return delivery
    try:
        order, created = orders.create_order(
            customer=user, restaurant=restaurant, total=Decimal(str(total)),
            idempotency_key=key, delivery=delivery,
        )
    except orders.IdempotencyConflict as exc:
        return error_response(str(exc), code="IDEMPOTENCY_CONFLICT", status=409)
    except ValueError as exc:
        return error_response(str(exc))
    return JsonResponse(
        order_json(order), status=201 if created else 200,
        headers={"Location": f"/api/orders/{order.pk}"},
    )


def get_order(request, order_id):
    """GET /api/orders/:id returns the order if the caller can see it."""
    if request.method != "GET":
        return method_not_allowed("GET")
    user = api_user(request)
    if isinstance(user, JsonResponse):
        return user
    order = visible_order(user, order_id)
    if order is None:
        return error_response("Order not found.", code="NOT_FOUND", status=404)
    return JsonResponse(order_json(order))


def update_status(request, order_id):
    """POST /api/orders/:id/status sends the requested change to the matching order function."""
    if request.method != "POST":
        return method_not_allowed("POST")
    user = api_user(request)
    if isinstance(user, JsonResponse):
        return user
    body = read_json(request)
    if isinstance(body, JsonResponse):
        return body
    status = body.get("status")
    if not has_text(status):
        return error_response("status must be a non-empty string.")
    if status not in ORDER_STATUSES:
        return error_response("Unknown order status.")
    order = visible_order(user, order_id)
    if order is None:
        return error_response("Order not found.", code="NOT_FOUND", status=404)
    try:
        # Each order function checks the current state under a database lock.
        if status == OrderStatus.CANCELLED:
            order = orders.cancel_order(order_id=order.pk, user=user)
        elif status in (OrderStatus.ACCEPTED, OrderStatus.READY):
            if user.role != User.Role.RESTAURANT:
                raise PermissionError("Only the order's restaurant can do that.")
            if status == OrderStatus.ACCEPTED:
                order = orders.accept_order(order_id=order.pk, restaurant=order.restaurant)
            else:
                order = orders.mark_order_ready(order_id=order.pk, restaurant=order.restaurant)
        elif status in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED):
            order = orders.advance_delivery(order_id=order.pk, user=user, status=status)
        else:
            raise ValueError("That status change is unavailable.")
    except PermissionError as exc:
        return error_response(str(exc), code="FORBIDDEN", status=403)
    except ValueError as exc:
        return error_response(str(exc), code="INVALID_TRANSITION", status=409)
    return JsonResponse(order_json(order))


def track_order(request, order_id):
    """GET /api/orders/:id/track opens an SSE stream for the order's customer."""
    if request.method != "GET":
        return method_not_allowed("GET")
    user = api_user(request, User.Role.CUSTOMER)
    if isinstance(user, JsonResponse):
        return user
    order = visible_order(user, order_id)
    if order is None:
        return error_response("Order not found.", code="NOT_FOUND", status=404)
    stream = async_tracking_stream if isinstance(request, ASGIRequest) else tracking_stream
    return StreamingHttpResponse(
        stream(order.pk, user.pk), content_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


def update_location(request, rider_id):
    """POST /api/riders/:id/location replaces that rider's last position and ping time."""
    if request.method != "POST":
        return method_not_allowed("POST")
    rider = rider_for_request(request, rider_id)
    if isinstance(rider, JsonResponse):
        return rider
    body = read_json(request)
    if isinstance(body, JsonResponse):
        return body
    location = read_location(body)
    if isinstance(location, JsonResponse):
        return location
    limited = rate_limit("location", rider.pk, LOCATION_REQUESTS_PER_MINUTE)
    if limited is not None:
        return limited
    lat, lng = location
    RiderLocation.objects.update_or_create(
        rider=rider, defaults={"lat": lat, "lng": lng, "seen_at": Now()},
    )
    return JsonResponse({
        "rider_id": rider.pk, "lat": lat, "lng": lng, "online": True,
    })


def list_offers(request, rider_id):
    """GET /api/riders/:id/offers lists the rider's offers that can still be accepted."""
    if request.method != "GET":
        return method_not_allowed("GET")
    rider = rider_for_request(request, rider_id)
    if isinstance(rider, JsonResponse):
        return rider
    return JsonResponse({
        "offers": [{"offer_id": offer.pk, "order_id": offer.order_id} for offer in dispatch.pending_offers(rider)],
    })


def accept_offer(request, rider_id, offer_id):
    """POST /api/riders/:id/offers/:offerId/accept hands the offer to dispatch for acceptance."""
    if request.method != "POST":
        return method_not_allowed("POST")
    rider = rider_for_request(request, rider_id)
    if isinstance(rider, JsonResponse):
        return rider
    body = read_json(request, optional=True)
    if isinstance(body, JsonResponse):
        return body
    try:
        offer = dispatch.accept_offer(rider=rider, offer_id=offer_id)
    except (Offer.DoesNotExist, ValidationError):
        return error_response("Offer not found.", code="NOT_FOUND", status=404)
    except ValueError as exc:
        return error_response(str(exc), code="OFFER_UNAVAILABLE", status=409)
    return JsonResponse({
        "offer_id": offer.pk,
        "order_id": offer.order_id,
        "rider_id": rider.pk,
        "status": offer.status,
    })


def payment_webhook(request):
    """POST /api/payments/webhook verifies a payment event before recording it."""
    if request.method != "POST":
        return method_not_allowed("POST")
    secret = settings.PAYMENT_WEBHOOK_SECRET
    if not secret:
        return error_response("Payment webhook is not configured.", code="UNAVAILABLE", status=503)
    signature = request.headers.get("X-Signature", "")
    match = re.fullmatch(r"t=([0-9]{1,12}),\s*v1=([0-9a-fA-F]{64})", signature)
    if not match:
        return error_response("Invalid payment signature.", code="INVALID_SIGNATURE", status=401)
    timestamp, received_signature = match.groups()
    # The provider signs the original bytes, including the JSON formatting.
    signed_body = timestamp.encode("ascii") + b"." + request.body
    expected_signature = hmac.digest(secret.encode("utf-8"), signed_body, "sha256").hex()
    if not hmac.compare_digest(received_signature.lower(), expected_signature):
        return error_response("Invalid payment signature.", code="INVALID_SIGNATURE", status=401)
    if abs(int(timestamp) - int(timezone.now().timestamp())) > 300:
        return error_response("Payment signature has expired.", code="STALE_SIGNATURE", status=401)
    event = read_json(request)
    if isinstance(event, JsonResponse):
        return event
    event_id = event.get("id")
    if not has_text(event_id):
        return error_response("id must be a non-empty string.")
    if event.get("type") != "payment.succeeded":
        return error_response("Unsupported event type.")
    data = event.get("data")
    if not isinstance(data, dict):
        return error_response("data must be an object.")
    order_id = data.get("order_id")
    if not has_text(order_id):
        return error_response("order_id must be a non-empty string.")
    amount = data.get("amount")
    if not number_in_range(amount, 0, 10**12):
        return error_response("data.amount must be a non-negative finite number up to 10^12.")
    try:
        _, created = orders.record_payment(
            order_id=order_id, event_id=event_id, amount=Decimal(str(amount)),
        )
    except (Order.DoesNotExist, ValidationError):
        return error_response("Order not found.", code="NOT_FOUND", status=404)
    except ValueError as exc:
        return error_response(str(exc), code="PAYMENT_CONFLICT", status=409)
    if not created:
        return error_response("This event was already recorded.", code="DUPLICATE_EVENT", status=409)
    return JsonResponse({"id": event_id, "processed": True, "message": "Payment recorded."})


def ask_support(request):
    """POST /api/support/ask authorizes the order before passing it to support_answer."""
    if request.method != "POST":
        return method_not_allowed("POST")
    user = api_user(request)
    if isinstance(user, JsonResponse):
        return user
    if user.role not in (User.Role.CUSTOMER, User.Role.ADMIN):
        return error_response("This role cannot ask support.", code="FORBIDDEN", status=403)
    body = read_json(request)
    if isinstance(body, JsonResponse):
        return body
    order_id = body.get("order_id")
    if not has_text(order_id):
        return error_response("order_id must be a non-empty string.")
    question = body.get("question")
    if not has_text(question) or len(question) > 500:
        return error_response("question must be a non-empty string of at most 500 characters.")
    order = visible_order(user, order_id)
    if order is None:
        return error_response("Order not found.", code="NOT_FOUND", status=404)
    limited = rate_limit("support", user.pk, SUPPORT_REQUESTS_PER_MINUTE)
    if limited is not None:
        return limited
    return JsonResponse(support_answer(order, question))


def create_actors(request):
    """POST /api/eval/actors creates test accounts, profiles, and tokens when enabled."""
    if request.method != "POST":
        return method_not_allowed("POST")
    if not settings.EVAL_ENABLED:
        return error_response("Endpoint not found.", code="NOT_FOUND", status=404)

    body = read_json(request)
    if isinstance(body, JsonResponse):
        return body
    roles = ("riders", "restaurants", "customers")
    counts = {}
    for role in roles:
        count = body.get(role)
        if type(count) is not int or not 0 <= count <= 10000:
            return error_response(f"{role} must be an integer between 0 and 10000.")
        counts[role] = count
    capacity = body.get("rider_capacity")
    if type(capacity) is not int or not 1 <= capacity <= 2147483647:
        return error_response("rider_capacity must be a positive 32-bit integer.")
    near = read_location(body.get("near"))
    if isinstance(near, JsonResponse):
        return near
    lat, lng = near
    actors: dict[str, list[dict[str, object]]] = {}
    # Provision users, profiles, and starting rider locations as one batch.
    with transaction.atomic():
        for group, role in zip(roles, (User.Role.RIDER, User.Role.RESTAURANT, User.Role.CUSTOMER)):
            users = [User(role=role) for _ in range(counts[group])]
            for user in users:
                user.username = f"eval-{user.pk.hex}"
                user.set_unusable_password()
            User.objects.bulk_create(users)
            if role == User.Role.RIDER:
                riders = [Rider(owner=user, capacity=capacity) for user in users]
                Rider.objects.bulk_create(riders)
                RiderLocation.objects.bulk_create([
                    RiderLocation(rider=rider, lat=lat, lng=lng) for rider in riders
                ])
                profiles = riders
            elif role == User.Role.RESTAURANT:
                restaurants = [Restaurant(owner=user, lat=lat, lng=lng) for user in users]
                Restaurant.objects.bulk_create(restaurants)
                profiles = restaurants
            else:
                profiles = users
            actors[group] = [
                {"id": profile.pk, "token": issue_token(user)}
                for user, profile in zip(users, profiles)
            ]
            if role == User.Role.RIDER:
                for actor in actors[group]:
                    actor["capacity"] = capacity

    return JsonResponse(actors)
