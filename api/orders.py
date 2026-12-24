from decimal import Decimal

from .models import MAX_ORDER_TOTAL, Order, User


class IdempotencyConflict(ValueError):
    """The key is already tied to a different order request."""


def create_order(*, customer, restaurant, total, idempotency_key):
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

    order, created = Order.objects.get_or_create(
        customer=customer,
        idempotency_key=key,
        defaults={"restaurant": restaurant, "total": total},
    )
    if not created and (order.restaurant_id != restaurant.pk or order.total != total):
        raise IdempotencyConflict("This idempotency key was already used for a different order.")
    return order, created
