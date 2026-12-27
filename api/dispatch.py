"""Worker offer selection and the rider's offer read and accept actions."""

from datetime import timedelta
from math import asin, cos, radians, sin, sqrt

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from .models import DispatchJob, Offer, Order, OrderStatus, Rider, RiderLocation


RADIUS_KM = 5
BATCH_PICKUP_TOLERANCE_KM = 0.25
BATCH_DROPOFF_RADIUS_KM = 0.5
OFFLINE_AFTER = timedelta(seconds=60)
OFFER_WINDOW = timedelta(seconds=30)
RETRY_AFTER = timedelta(seconds=5)
ACTIVE_ASSIGNMENT = Q(status=Offer.Status.ACCEPTED, released_at__isnull=True)


def distance_km(lat1, lng1, lat2, lng2):
    lat_delta = radians(lat2 - lat1)
    lng_delta = radians(lng2 - lng1)
    value = sin(lat_delta / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(lng_delta / 2) ** 2
    return 12742 * asin(sqrt(min(1, max(0, value))))


def choose_rider(order, now):
    """Find a fresh rider with room for the order, with optional route batching."""
    latitude, longitude = order.restaurant.lat, order.restaurant.lng
    recent = Offer.objects.filter(order=order, offered_at__gt=now - OFFLINE_AFTER)
    busy = (
        Q(rider__offers__status=Offer.Status.ACCEPTED, rider__offers__released_at__isnull=True)
        | Q(rider__offers__status=Offer.Status.PENDING, rider__offers__expires_at__gt=now)
    )
    # Narrow by time and latitude in SQL before calculating each candidate's distance.
    nearby = (
        RiderLocation.objects.filter(
            rider__owner__is_active=True, seen_at__gt=now - OFFLINE_AFTER,
            lat__range=(latitude - RADIUS_KM / 110, latitude + RADIUS_KM / 110),
        )
        .exclude(rider_id__in=recent.values("rider_id"))
        .annotate(occupied=Count("rider__offers", filter=busy))
        .filter(occupied__lt=F("rider__capacity"))
        .values_list("rider_id", "lat", "lng")
    )
    pickup_distances = {
        rider_id: distance_km(latitude, longitude, lat, lng)
        for rider_id, lat, lng in nearby
    }
    best = min(((distance, rider_id) for rider_id, distance in pickup_distances.items()), default=None)
    if best is None or best[0] > RADIUS_KM:
        return None
    if not settings.ROUTE_BATCHING_ENABLED or order.delivery_lat is None or order.delivery_lng is None:
        return best[1]

    # A second order can share a pickup if it stays close to the nearest rider's distance.
    pickup_limit = min(RADIUS_KM, best[0] + BATCH_PICKUP_TOLERANCE_KM)
    shared_pickups = Offer.objects.filter(
        ACTIVE_ASSIGNMENT,
        rider_id__in=[rider_id for rider_id, distance in pickup_distances.items() if distance <= pickup_limit],
        rider__capacity=2,
        order__restaurant_id=order.restaurant_id,
        order__status=OrderStatus.READY,
        order__delivery_lat__isnull=False,
        order__delivery_lng__isnull=False,
    ).values_list("rider_id", "order__delivery_lat", "order__delivery_lng")
    batch = min(
        (
            (pickup_distances[rider_id], rider_id)
            for rider_id, lat, lng in shared_pickups
            if distance_km(order.delivery_lat, order.delivery_lng, lat, lng) <= BATCH_DROPOFF_RADIUS_KM
        ),
        default=best,
    )
    return batch[1]


def run_dispatch_batch(limit=100):
    """Find the next due jobs for one worker pass."""
    due_ids = list(
        DispatchJob.objects.filter(run_after__lte=timezone.now())
        .order_by("run_after").values_list("pk", flat=True)[:limit]
    )
    for order_id in due_ids:
        dispatch_order(order_id)
    return len(due_ids)


def dispatch_order(order_id):
    """Check one due order and create, expire, or reschedule its offer."""
    with transaction.atomic():
        order = Order.objects.select_for_update(
            skip_locked=connection.features.has_select_for_update_skip_locked,
        ).filter(pk=order_id).first()
        if order is None:
            return
        now = timezone.now()
        job = DispatchJob.objects.filter(order=order, run_after__lte=now).first()
        if job is None:
            return
        if order.status != OrderStatus.READY or order.offers.filter(status=Offer.Status.ACCEPTED).exists():
            job.delete()
            return
        pending = order.offers.filter(status=Offer.Status.PENDING).first()
        if pending is not None and pending.expires_at <= now:
            pending.status = Offer.Status.EXPIRED
            pending.save(update_fields=["status"])
            pending = None
        if pending is not None:
            job.run_after = pending.expires_at
            job.save(update_fields=["run_after"])
            return

        job.run_after = now + RETRY_AFTER
        rider_id = choose_rider(order, now)
        if rider_id is not None:
            # Another order may have used this rider's slot since candidate selection.
            rider = Rider.objects.select_for_update().get(pk=rider_id)
            now = timezone.now()
            busy = ACTIVE_ASSIGNMENT | Q(status=Offer.Status.PENDING, expires_at__gt=now)
            fresh = RiderLocation.objects.filter(
                rider=rider, seen_at__gt=now - OFFLINE_AFTER, rider__owner__is_active=True,
            ).exists()
            if fresh and rider.offers.filter(busy).count() < rider.capacity:
                job.run_after = now + OFFER_WINDOW
                Offer.objects.create(order=order, rider=rider, offered_at=now, expires_at=job.run_after)
        job.save(update_fields=["run_after"])


def pending_offers(rider):
    """Return offers that are still pending before their deadline."""
    return rider.offers.filter(
        status=Offer.Status.PENDING, expires_at__gt=timezone.now(), order__status=OrderStatus.READY,
    ).order_by("expires_at")


def accept_offer(*, rider, offer_id):
    """Assign the rider and remove the job if the offer is still available."""
    with transaction.atomic():
        offer = Offer.objects.get(pk=offer_id, rider=rider)
        # Lock in the same order as the worker. The rider lock also covers other orders.
        order = Order.objects.select_for_update().get(pk=offer.order_id)
        rider = Rider.objects.select_for_update().get(pk=rider.pk)
        offer.refresh_from_db()
        if offer.status == Offer.Status.ACCEPTED:
            return offer
        now = timezone.now()
        if order.status != OrderStatus.READY or offer.status != Offer.Status.PENDING or now >= offer.expires_at:
            raise ValueError("This offer is no longer available.")
        if not RiderLocation.objects.filter(rider=rider, seen_at__gt=now - OFFLINE_AFTER).exists():
            raise ValueError("Send a location update before accepting an offer.")
        if rider.offers.filter(ACTIVE_ASSIGNMENT).count() >= rider.capacity:
            raise ValueError("This rider is already at capacity.")
        offer.status = Offer.Status.ACCEPTED
        offer.accepted_at = now
        offer.save(update_fields=["status", "accepted_at"])
        DispatchJob.objects.filter(order=order).delete()
    return offer
