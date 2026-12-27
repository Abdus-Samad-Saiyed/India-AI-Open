"""Order state changes called by the HTTP views."""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import MAX_ORDER_TOTAL, DispatchJob, Offer, Order, OrderStatus, PaymentEvent, Rider, User


class IdempotencyConflict(ValueError):
    """The key is already tied to a different order request."""


def create_order(*, customer, restaurant, total, idempotency_key, delivery=None):
    """Return (order, created) for the customer's order request."""
    if customer.role != User.Role.CUSTOMER:
        raise ValueError("Only customers can create orders.")
    key = idempotency_key.strip() if isinstance(idempotency_key, str) else ""
    if not key or len(key) > 255:
        raise ValueError("An idempotency key of 1 to 255 characters is required.")
    if (
        not isinstance(total, Decimal)
        or not total.is_finite()
        or not 0 <= total <= MAX_ORDER_TOTAL
        or total != total.quantize(Decimal("0.01"))
    ):
        raise ValueError("Total must be a decimal from 0 to 10^12 with at most two decimal places.")

    lat, lng = delivery if delivery is not None else (None, None)
    # The database's unique customer and key pair makes concurrent retries safe.
    order, created = Order.objects.get_or_create(
        customer=customer,
        idempotency_key=key,
        defaults={"restaurant": restaurant, "total": total, "delivery_lat": lat, "delivery_lng": lng},
    )
    if not created and (
        order.restaurant_id != restaurant.pk or order.total != total
        or (order.delivery_lat, order.delivery_lng) != (lat, lng)
    ):
        raise IdempotencyConflict("This idempotency key was already used for a different order.")
    return order, created


def record_payment(*, order_id, event_id, amount):
    """Record an already verified payment event and return (event, created)."""
    if not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 255:
        raise ValueError("A payment event ID of 1 to 255 characters is required.")

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount != order.total:
            raise ValueError("Payment amount must match the order total.")

        event, created = PaymentEvent.objects.get_or_create(
            event_id=event_id, defaults={"order": order, "amount": amount},
        )
        if not created and (event.order_id != order.pk or event.amount != amount):
            raise ValueError("This payment event ID was already used for a different payment.")
        if created and order.paid_at is None:
            order.paid_at = event.received_at
            order.save(update_fields=["paid_at"])

    return event, created


def accept_order(*, order_id, restaurant):
    """Move a paid PLACED order to ACCEPTED for its restaurant."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.restaurant_id != restaurant.pk:
            raise PermissionError("Only the order's restaurant can accept it.")
        if order.status != OrderStatus.PLACED:
            raise ValueError("Only placed orders can be accepted.")
        if order.paid_at is None:
            raise ValueError("Payment is required before accepting the order.")

        order.status = OrderStatus.ACCEPTED
        order.save(update_fields=["status"])

    return order


def mark_order_ready(*, order_id, restaurant):
    """Save the READY status and queue its dispatch job in one transaction."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.restaurant_id != restaurant.pk:
            raise PermissionError("Only the order's restaurant can mark it ready.")
        if order.status != OrderStatus.ACCEPTED:
            raise ValueError("Only accepted orders can be marked ready.")

        order.status = OrderStatus.READY
        order.save(update_fields=["status"])
        DispatchJob.objects.create(order=order)

    return order


def cancel_order(*, order_id, user):
    """Check who can cancel, then clear pending work and release any assigned slot."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if user.role == User.Role.ADMIN:
            allowed = (OrderStatus.PLACED, OrderStatus.ACCEPTED, OrderStatus.READY)
        elif user.role == User.Role.CUSTOMER and order.customer_id == user.pk:
            allowed = (OrderStatus.PLACED,)
        elif user.role == User.Role.RESTAURANT and order.restaurant.owner_id == user.pk:
            allowed = (OrderStatus.PLACED, OrderStatus.ACCEPTED)
        else:
            raise PermissionError("This account cannot cancel the order.")
        if order.status not in allowed:
            raise ValueError("The order cannot be cancelled at its current status.")
        order.status = OrderStatus.CANCELLED
        order.save(update_fields=["status"])
        DispatchJob.objects.filter(order=order).delete()
        order.offers.filter(status=Offer.Status.PENDING).update(status=Offer.Status.CANCELLED)
        assignment = order.offers.filter(status=Offer.Status.ACCEPTED, released_at__isnull=True).first()
        if assignment:
            Rider.objects.select_for_update().get(pk=assignment.rider_id)
            assignment.released_at = timezone.now()
            assignment.save(update_fields=["released_at"])
    return order


def advance_delivery(*, order_id, user, status):
    """Let the assigned rider record pickup or delivery."""
    previous = {
        OrderStatus.PICKED_UP: OrderStatus.READY,
        OrderStatus.DELIVERED: OrderStatus.PICKED_UP,
    }
    if status not in previous:
        raise ValueError("That status change is unavailable.")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        assignment = order.offers.filter(
            rider__owner=user, status=Offer.Status.ACCEPTED, released_at__isnull=True,
        ).first()
        if user.role != User.Role.RIDER or assignment is None:
            raise PermissionError("Only the assigned rider can do that.")
        if order.status != previous[status]:
            raise ValueError("That delivery transition is not allowed.")
        if status == OrderStatus.DELIVERED:
            Rider.objects.select_for_update().get(pk=assignment.rider_id)
            assignment.released_at = timezone.now()
            assignment.save(update_fields=["released_at"])
        order.status = status
        order.save(update_fields=["status"])
    return order
