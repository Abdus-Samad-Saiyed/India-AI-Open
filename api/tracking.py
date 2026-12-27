import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from math import ceil
from time import sleep
from uuid import UUID

from asgiref.sync import sync_to_async
from django.db import close_old_connections, connection
from django.utils import timezone

from .dispatch import OFFLINE_AFTER, distance_km
from .models import Offer, Order, OrderStatus


def tracking_snapshot(order):
    """Build the current status, rider position, and ETA for tracking or support."""
    assignment = order.offers.select_related("rider__location").filter(
        status=Offer.Status.ACCEPTED,
    ).first()
    location = getattr(assignment.rider, "location", None) if assignment else None
    if location is not None and location.seen_at <= timezone.now() - OFFLINE_AFTER:
        location = None
    eta = None
    if order.status == OrderStatus.DELIVERED:
        eta = 0
    elif location is not None and order.status in (OrderStatus.READY, OrderStatus.PICKED_UP):
        pickup = (order.restaurant.lat, order.restaurant.lng)
        dropoff = (
            (order.delivery_lat, order.delivery_lng)
            if order.delivery_lat is not None and order.delivery_lng is not None else pickup
        )
        rider_point = (location.lat, location.lng)
        if order.status == OrderStatus.READY:
            distance = distance_km(*rider_point, *pickup) + distance_km(*pickup, *dropoff)
            eta = 120 + ceil(distance * 1.25 / 18 * 3600)
        else:
            eta = ceil(distance_km(*rider_point, *dropoff) * 1.25 / 18 * 3600)
    return {
        "id": str(order.pk), "status": order.status, "total": float(order.total),
        "rider_id": str(assignment.rider_id) if assignment else None,
        "rider_location": {"lat": location.lat, "lng": location.lng} if location else None,
        "eta_seconds": eta,
    }


def tracking_ticks(order_id: UUID, customer_id: UUID) -> Iterator[tuple[str, bool]]:
    """Read snapshots, emitting changes or keep-alives until tracking finishes."""
    previous = None
    for second in range(120):
        order = Order.objects.select_related("restaurant").filter(
            pk=order_id, customer_id=customer_id, customer__is_active=True,
        ).first()
        if order is None:
            return
        snapshot = tracking_snapshot(order)
        if not connection.in_atomic_block:
            close_old_connections()
        event = ""
        if snapshot != previous:
            event = f"event: tracking\ndata: {json.dumps(snapshot)}\n\n"
            previous = snapshot
        elif second % 15 == 0:
            event = ": keep-alive\n\n"
        yield event, order.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED)


def tracking_stream(order_id: UUID, customer_id: UUID) -> Iterator[bytes]:
    for event, finished in tracking_ticks(order_id, customer_id):
        if event:
            yield event.encode("utf-8")
        if finished:
            return
        sleep(1)


async def async_tracking_stream(order_id: UUID, customer_id: UUID) -> AsyncIterator[bytes]:
    """Run the database reads off the ASGI event loop and stream the same events."""
    ticks = tracking_ticks(order_id, customer_id)
    next_tick = sync_to_async(next)
    while (tick := await next_tick(ticks, None)) is not None:
        event, finished = tick
        if event:
            yield event.encode("utf-8")
        if finished:
            return
        await asyncio.sleep(1)
