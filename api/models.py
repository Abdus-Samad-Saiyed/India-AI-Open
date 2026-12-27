from decimal import Decimal
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


MAX_ORDER_TOTAL = Decimal("1000000000000")


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = "CUSTOMER"
        RESTAURANT = "RESTAURANT"
        RIDER = "RIDER"
        ADMIN = "ADMIN"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.CUSTOMER)


class Restaurant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="restaurant",
        limit_choices_to={"role": User.Role.RESTAURANT},
    )
    lat = models.FloatField(default=0)
    lng = models.FloatField(default=0)


class Rider(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="rider",
        limit_choices_to={"role": User.Role.RIDER},
    )
    capacity = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(capacity__gte=1), name="rider_capacity_positive"),
        ]


class RiderLocation(models.Model):
    """One row per rider, updated on each location ping."""

    rider = models.OneToOneField(
        Rider, on_delete=models.CASCADE, primary_key=True, related_name="location",
    )
    lat = models.FloatField(db_index=True)
    lng = models.FloatField()
    seen_at = models.DateTimeField(default=timezone.now, db_index=True)


class OrderStatus(models.TextChoices):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    READY = "READY"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class Order(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="orders",
        limit_choices_to={"role": User.Role.CUSTOMER},
    )
    restaurant = models.ForeignKey(
        Restaurant, on_delete=models.PROTECT, related_name="orders",
    )
    status = models.CharField(
        max_length=10, choices=OrderStatus.choices, default=OrderStatus.PLACED,
    )
    total = models.DecimalField(max_digits=15, decimal_places=2)
    delivery_lat = models.FloatField(null=True, blank=True)
    delivery_lng = models.FloatField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "idempotency_key"], name="unique_customer_order_key",
            ),
            models.CheckConstraint(
                condition=models.Q(total__gte=0, total__lte=MAX_ORDER_TOTAL),
                name="order_total_in_range",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=OrderStatus.values),
                name="order_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(paid_at__isnull=False) | models.Q(
                    status__in=[OrderStatus.PLACED, OrderStatus.CANCELLED],
                ),
                name="order_requires_payment_after_placement",
            ),
        ]


class PaymentEvent(models.Model):
    """A verified payment keyed by the provider's event ID for replay checks."""

    event_id = models.CharField(max_length=255, unique=True)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payment_events")
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    received_at = models.DateTimeField(auto_now_add=True)


class DispatchJob(models.Model):
    """One dispatch job per order, due when run_after is reached."""

    order = models.OneToOneField(
        Order, on_delete=models.CASCADE, primary_key=True, related_name="dispatch_job",
    )
    run_after = models.DateTimeField(default=timezone.now, db_index=True)


class Offer(models.Model):
    """An offer becomes the assignment when accepted. Releasing it frees a slot."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        ACCEPTED = "ACCEPTED"
        EXPIRED = "EXPIRED"
        CANCELLED = "CANCELLED"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="offers")
    order_id: UUID
    rider = models.ForeignKey(Rider, on_delete=models.PROTECT, related_name="offers")
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    offered_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order"], condition=models.Q(status__in=["PENDING", "ACCEPTED"]),
                name="one_live_offer_per_order",
            ),
        ]
        indexes = [
            models.Index(fields=["rider", "status", "expires_at"], name="rider_offer_lookup"),
        ]
