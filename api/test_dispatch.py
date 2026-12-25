from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from .auth import issue_token
from .dispatch import OFFLINE_AFTER, OFFER_WINDOW, accept_offer, run_dispatch_batch
from .models import DispatchJob, Offer, OrderStatus, Restaurant, Rider, RiderLocation, User
from .orders import accept_order, advance_delivery, create_order, mark_order_ready, record_payment


def ready_order(customer, restaurant, key, *, delivery=None):
    order, _ = create_order(
        customer=customer, restaurant=restaurant, total=Decimal("100"), idempotency_key=key,
        delivery=delivery,
    )
    record_payment(order_id=order.pk, event_id=key, amount=Decimal("100"))
    accept_order(order_id=order.pk, restaurant=restaurant)
    return mark_order_ready(order_id=order.pk, restaurant=restaurant)


def add_rider(name, lat, *, seen_at=None):
    user = User.objects.create_user(username=name, role=User.Role.RIDER)
    rider = Rider.objects.create(owner=user)
    RiderLocation.objects.create(rider=rider, lat=lat, lng=77.2, seen_at=seen_at or timezone.now())
    return rider


class DispatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer = User.objects.create_user(username="dispatch-buyer")
        owner = User.objects.create_user(username="dispatch-kitchen", role=User.Role.RESTAURANT)
        cls.restaurant = Restaurant.objects.create(owner=owner, lat=28.6, lng=77.2)
        cls.near = add_rider("near", 28.601)
        cls.far = add_rider("far", 28.62)

    def test_worker_offers_to_nearest_rider_and_delivery_frees_capacity(self):
        order = ready_order(self.buyer, self.restaurant, "lunch")
        self.assertFalse(order.offers.exists())
        self.assertEqual(run_dispatch_batch(), 1)
        offer = order.offers.get()
        self.assertEqual(offer.rider_id, self.near.pk)
        self.assertEqual(offer.expires_at - offer.offered_at, OFFER_WINDOW)
        route = f"/api/riders/{self.near.pk}/offers"
        headers = {"Authorization": f"Bearer {issue_token(self.near.owner)}"}
        response = self.client.get(route, headers=headers)
        self.assertEqual(response.json(), {"offers": [{"offer_id": str(offer.pk), "order_id": str(order.pk)}]})
        response = self.client.generic("POST", f"{route}/{offer.pk}/accept", headers=headers)
        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(response.json()["status"], Offer.Status.ACCEPTED)
        self.assertFalse(DispatchJob.objects.filter(pk=order.pk).exists())
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.READY)
        status_url = f"/api/orders/{order.pk}/status"
        for status in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED):
            response = self.client.post(status_url, {"status": status}, content_type="application/json", headers=headers)
            self.assertEqual(response.json()["status"], status)
        offer.refresh_from_db()
        self.assertIsNotNone(offer.released_at)

    def test_late_acceptance_expires_and_next_rider_gets_offer(self):
        order = ready_order(self.buyer, self.restaurant, "late")
        run_dispatch_batch()
        first = order.offers.get()
        now = timezone.now()
        Offer.objects.filter(pk=first.pk).update(expires_at=now)
        DispatchJob.objects.filter(pk=order.pk).update(run_after=now)
        with self.assertRaisesMessage(ValueError, "no longer available"):
            accept_offer(rider=self.near, offer_id=first.pk)
        run_dispatch_batch()
        first.refresh_from_db()
        self.assertEqual(first.status, Offer.Status.EXPIRED)
        self.assertEqual(order.offers.get(status=Offer.Status.PENDING).rider_id, self.far.pk)

    def test_offline_and_outside_radius_are_skipped(self):
        RiderLocation.objects.filter(rider=self.near).update(seen_at=timezone.now() - OFFLINE_AFTER)
        RiderLocation.objects.filter(rider=self.far).update(lat=29.0)
        order = ready_order(self.buyer, self.restaurant, "offline")
        run_dispatch_batch()
        self.assertFalse(order.offers.exists())
        self.assertGreater(DispatchJob.objects.get(pk=order.pk).run_after, timezone.now())

    def test_pending_offer_uses_capacity_for_candidate_selection(self):
        first = ready_order(self.buyer, self.restaurant, "first")
        second = ready_order(self.buyer, self.restaurant, "second")
        run_dispatch_batch()
        self.assertEqual(first.offers.get().rider_id, self.near.pk)
        self.assertEqual(second.offers.get().rider_id, self.far.pk)

    def test_dispatch_summary_counts_waiting_orders_offers_and_offline_riders(self):
        order = ready_order(self.buyer, self.restaurant, "waiting")
        now = timezone.now()
        Offer.objects.create(order=order, rider=self.near, expires_at=now)
        Offer.objects.create(order=order, rider=self.far, status=Offer.Status.EXPIRED, expires_at=now)
        RiderLocation.objects.filter(rider=self.far).update(seen_at=now - OFFLINE_AFTER)
        Rider.objects.create(owner=User.objects.create_user(username="new-rider", role=User.Role.RIDER))
        admin = User.objects.create_user(username="ops", role=User.Role.ADMIN)

        route = "/api/admin/dispatch"
        self.assertEqual(self.client.get(route).status_code, 401)
        self.assertEqual(self.client.get(
            route, headers={"Authorization": f"Bearer {issue_token(self.buyer)}"},
        ).status_code, 403)
        response = self.client.get(route, headers={"Authorization": f"Bearer {issue_token(admin)}"})
        self.assertEqual(response.json(), {"waiting_orders": 1, "expired_offers": 2, "offline_riders": 2})

    def first_order_for_batch(self):
        self.near.capacity = 2
        self.near.save(update_fields=["capacity"])
        first = ready_order(self.buyer, self.restaurant, "first", delivery=(28.626, 77.214))
        run_dispatch_batch()
        accept_offer(rider=self.near, offer_id=first.offers.get().pk)
        RiderLocation.objects.filter(rider=self.far).update(lat=self.restaurant.lat)
        return first

    @override_settings(ROUTE_BATCHING_ENABLED=True)
    def test_route_batching_prefers_a_shared_pickup(self):
        first = self.first_order_for_batch()
        second = ready_order(self.buyer, self.restaurant, "second", delivery=(28.627, 77.214))
        run_dispatch_batch()
        second_offer = second.offers.get()
        self.assertEqual(second_offer.rider_id, self.near.pk)
        accept_offer(rider=self.near, offer_id=second_offer.pk)

        third = ready_order(self.buyer, self.restaurant, "third", delivery=(28.628, 77.214))
        run_dispatch_batch()
        self.assertEqual(third.offers.get().rider_id, self.far.pk)

        for order in (first, second):
            for status in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED):
                advance_delivery(order_id=order.pk, user=self.near.owner, status=status)
            self.assertIsNotNone(order.offers.get().released_at)

    @override_settings(ROUTE_BATCHING_ENABLED=False)
    def test_route_batching_can_be_disabled(self):
        self.first_order_for_batch()
        second = ready_order(self.buyer, self.restaurant, "second", delivery=(28.627, 77.214))
        run_dispatch_batch()
        self.assertEqual(second.offers.get().rider_id, self.far.pk)

    @override_settings(ROUTE_BATCHING_ENABLED=True)
    def test_route_batching_skips_distant_or_missing_dropoffs(self):
        self.first_order_for_batch()
        self.far.capacity = 2
        self.far.save(update_fields=["capacity"])
        for key, delivery in (("distant", (28.65, 77.214)), ("missing", None)):
            with self.subTest(key=key):
                second = ready_order(self.buyer, self.restaurant, key, delivery=delivery)
                run_dispatch_batch()
                self.assertEqual(second.offers.get().rider_id, self.far.pk)

    @override_settings(ROUTE_BATCHING_ENABLED=True)
    def test_route_batching_skips_a_farther_pickup(self):
        self.first_order_for_batch()
        RiderLocation.objects.filter(rider=self.near).update(lat=28.61)
        second = ready_order(self.buyer, self.restaurant, "second", delivery=(28.627, 77.214))
        run_dispatch_batch()
        self.assertEqual(second.offers.get().rider_id, self.far.pk)

    @patch("api.tracking.sleep")
    def test_tracking_updates_eta_and_is_private(self, unused_sleep):
        order = ready_order(self.buyer, self.restaurant, "tracking")
        order.delivery_lat, order.delivery_lng = 28.63, 77.2
        order.save(update_fields=["delivery_lat", "delivery_lng"])
        run_dispatch_batch()
        accept_offer(rider=self.near, offer_id=order.offers.get().pk)
        other = User.objects.create_user(username="other-customer")
        route = f"/api/orders/{order.pk}/track"
        denied = self.client.get(route, headers={"Authorization": f"Bearer {issue_token(other)}"})
        self.assertEqual(denied.status_code, 404)
        response = self.client.get(route, headers={"Authorization": f"Bearer {issue_token(self.buyer)}"})
        self.assertEqual(response["Content-Type"], "text/event-stream")
        stream = iter(response.streaming_content)
        try:
            first = json.loads(next(stream).splitlines()[1][6:])
            self.assertEqual(first["rider_location"]["lat"], 28.601)
            RiderLocation.objects.filter(rider=self.near).update(lat=28.6)
            second = json.loads(next(stream).splitlines()[1][6:])
            self.assertEqual(second["rider_location"]["lat"], 28.6)
            self.assertLess(second["eta_seconds"], first["eta_seconds"])
        finally:
            order.status = OrderStatus.DELIVERED
            order.save(update_fields=["status"])
            list(stream)


@skipUnless(connection.vendor == "postgresql", "Test concurrent offer acceptance on PostgreSQL.")
class DispatchRaceTests(TransactionTestCase):
    def test_one_rider_slot_cannot_be_accepted_twice(self):
        buyer = User.objects.create_user(username="race-buyer")
        owner = User.objects.create_user(username="race-kitchen", role=User.Role.RESTAURANT)
        restaurant = Restaurant.objects.create(owner=owner, lat=28.6, lng=77.2)
        rider = add_rider("race-rider", 28.601)
        orders = [ready_order(buyer, restaurant, key) for key in ("one", "two")]
        offers = [
            Offer.objects.create(order=order, rider=rider, expires_at=timezone.now() + OFFER_WINDOW)
            for order in orders
        ]
        start = Barrier(2)

        def try_accept(offer):
            try:
                start.wait(timeout=5)
                accept_offer(rider=rider, offer_id=offer.pk)
                return True
            except ValueError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(try_accept, offers))
        self.assertEqual(sum(outcomes), 1)
        self.assertEqual(Offer.objects.filter(rider=rider, status=Offer.Status.ACCEPTED).count(), 1)
