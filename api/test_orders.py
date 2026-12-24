from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless

from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from .models import DispatchJob, Order, OrderStatus, PaymentEvent, Restaurant, User
from .orders import IdempotencyConflict, accept_order, create_order, mark_order_ready, record_payment


class CreateOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = User.objects.create_user(username="buyer")
        owner = User.objects.create_user(username="kitchen", role=User.Role.RESTAURANT)
        cls.restaurant = Restaurant.objects.create(owner=owner)

    def test_creates_placed_order(self):
        order, created = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )

        self.assertTrue(created)
        self.assertEqual(order.status, OrderStatus.PLACED)
        self.assertEqual(Order.objects.get(pk=order.pk).total, Decimal("250.00"))

    def test_repeat_returns_same_order(self):
        first, _ = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )
        repeat, created = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250"), idempotency_key=" lunch ",
        )

        self.assertFalse(created)
        self.assertEqual(repeat.pk, first.pk)
        self.assertEqual(Order.objects.count(), 1)

    def test_repeat_with_changed_details_raises_conflict(self):
        first, _ = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )
        other_owner = User.objects.create_user(username="other", role=User.Role.RESTAURANT)
        other_restaurant = Restaurant.objects.create(owner=other_owner)

        for restaurant, total in (
            (self.restaurant, Decimal("251.00")),
            (other_restaurant, Decimal("250.00")),
        ):
            with self.subTest(restaurant=restaurant.pk, total=total):
                with self.assertRaises(IdempotencyConflict):
                    create_order(
                        customer=self.customer, restaurant=restaurant,
                        total=total, idempotency_key="lunch",
                    )

        first.refresh_from_db()
        self.assertEqual(first.total, Decimal("250.00"))
        self.assertEqual(first.restaurant_id, self.restaurant.pk)
        self.assertEqual(Order.objects.count(), 1)

    def test_two_customers_can_use_same_key(self):
        other_customer = User.objects.create_user(username="second-buyer")
        first, _ = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )
        second, created = create_order(
            customer=other_customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )

        self.assertTrue(created)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(Order.objects.count(), 2)

    def test_database_rejects_duplicate_key_for_customer(self):
        Order.objects.create(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.create(
                customer=self.customer, restaurant=self.restaurant,
                total=Decimal("250.00"), idempotency_key="lunch",
            )

    def test_missing_key_and_invalid_totals_do_not_create_orders(self):
        for key, total in (
            (" ", Decimal("250.00")),
            ("x" * 256, Decimal("250.00")),
            ("lunch", Decimal("-1.00")),
            ("lunch", Decimal("1.001")),
            ("lunch", Decimal("NaN")),
        ):
            with self.subTest(key=key, total=total):
                with self.assertRaises(ValueError):
                    create_order(
                        customer=self.customer, restaurant=self.restaurant,
                        total=total, idempotency_key=key,
                    )
        self.assertFalse(Order.objects.exists())

    def test_only_customer_can_create_order(self):
        with self.assertRaisesMessage(ValueError, "Only customers can create orders."):
            create_order(
                customer=self.restaurant.owner, restaurant=self.restaurant,
                total=Decimal("250.00"), idempotency_key="lunch",
            )
        self.assertFalse(Order.objects.exists())


class PaymentAcceptanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = User.objects.create_user(username="buyer")
        owner = User.objects.create_user(username="kitchen", role=User.Role.RESTAURANT)
        cls.restaurant = Restaurant.objects.create(owner=owner)
        cls.order, _ = create_order(
            customer=cls.customer, restaurant=cls.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )

    def test_payment_keeps_order_placed_until_restaurant_accepts(self):
        event, created = record_payment(
            order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250.00"),
        )

        self.order.refresh_from_db()
        self.assertTrue(created)
        self.assertEqual(self.order.paid_at, event.received_at)
        self.assertEqual(self.order.status, OrderStatus.PLACED)

        accept_order(order_id=self.order.pk, restaurant=self.restaurant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.ACCEPTED)

    def test_unpaid_order_cannot_be_accepted(self):
        with self.assertRaisesMessage(ValueError, "Payment is required"):
            accept_order(order_id=self.order.pk, restaurant=self.restaurant)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.PLACED)

    def test_wrong_restaurant_cannot_accept_paid_order(self):
        record_payment(order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250.00"))
        other_owner = User.objects.create_user(username="other-kitchen", role=User.Role.RESTAURANT)
        other_restaurant = Restaurant.objects.create(owner=other_owner)

        with self.assertRaises(PermissionError):
            accept_order(order_id=self.order.pk, restaurant=other_restaurant)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.PLACED)

    def test_duplicate_payment_returns_existing_event(self):
        first, _ = record_payment(
            order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250.00"),
        )
        repeat, created = record_payment(
            order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250"),
        )

        self.order.refresh_from_db()
        self.assertFalse(created)
        self.assertEqual(repeat.pk, first.pk)
        self.assertEqual(self.order.paid_at, first.received_at)
        self.assertEqual(PaymentEvent.objects.count(), 1)

    def test_second_payment_event_preserves_first_payment_time(self):
        first, _ = record_payment(
            order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250.00"),
        )
        record_payment(order_id=self.order.pk, event_id="evt-second", amount=Decimal("250.00"))

        self.order.refresh_from_db()
        self.assertEqual(self.order.paid_at, first.received_at)
        self.assertEqual(PaymentEvent.objects.count(), 2)

    def test_payment_amount_must_match_total(self):
        with self.assertRaisesMessage(ValueError, "Payment amount must match the order total."):
            record_payment(order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("249.00"))
        self.order.refresh_from_db()
        self.assertIsNone(self.order.paid_at)
        self.assertFalse(PaymentEvent.objects.exists())

    def test_payment_id_cannot_be_reused_for_another_order(self):
        record_payment(order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250.00"))
        other_order, _ = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("250.00"), idempotency_key="dinner",
        )

        with self.assertRaisesMessage(ValueError, "payment event ID was already used"):
            record_payment(order_id=other_order.pk, event_id="evt-lunch", amount=Decimal("250.00"))
        other_order.refresh_from_db()
        self.assertIsNone(other_order.paid_at)
        self.assertEqual(PaymentEvent.objects.count(), 1)

    def test_accepted_order_cannot_be_accepted_again(self):
        record_payment(order_id=self.order.pk, event_id="evt-lunch", amount=Decimal("250.00"))
        accept_order(order_id=self.order.pk, restaurant=self.restaurant)

        with self.assertRaisesMessage(ValueError, "Only placed orders can be accepted."):
            accept_order(order_id=self.order.pk, restaurant=self.restaurant)

    def test_database_rejects_accepting_an_unpaid_order(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.filter(pk=self.order.pk).update(status=OrderStatus.ACCEPTED)


class ReadyOrderTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = User.objects.create_user(username="buyer")
        owner = User.objects.create_user(username="kitchen", role=User.Role.RESTAURANT)
        cls.restaurant = Restaurant.objects.create(owner=owner)
        order, _ = create_order(
            customer=cls.customer, restaurant=cls.restaurant,
            total=Decimal("250.00"), idempotency_key="lunch",
        )
        record_payment(order_id=order.pk, event_id="evt-lunch", amount=Decimal("250.00"))
        cls.order = accept_order(order_id=order.pk, restaurant=cls.restaurant)

    def test_marking_accepted_order_ready_creates_due_job(self):
        mark_order_ready(order_id=self.order.pk, restaurant=self.restaurant)

        self.order.refresh_from_db()
        job = DispatchJob.objects.get(order=self.order)
        self.assertEqual(self.order.status, OrderStatus.READY)
        self.assertLessEqual(job.run_after, timezone.now())

    def test_wrong_restaurant_cannot_mark_order_ready(self):
        other_owner = User.objects.create_user(username="other-kitchen", role=User.Role.RESTAURANT)
        other_restaurant = Restaurant.objects.create(owner=other_owner)

        with self.assertRaises(PermissionError):
            mark_order_ready(order_id=self.order.pk, restaurant=other_restaurant)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.ACCEPTED)
        self.assertFalse(DispatchJob.objects.exists())

    def test_placed_order_cannot_skip_acceptance(self):
        placed, _ = create_order(
            customer=self.customer, restaurant=self.restaurant,
            total=Decimal("200.00"), idempotency_key="dinner",
        )

        with self.assertRaisesMessage(ValueError, "Only accepted orders can be marked ready."):
            mark_order_ready(order_id=placed.pk, restaurant=self.restaurant)
        placed.refresh_from_db()
        self.assertEqual(placed.status, OrderStatus.PLACED)
        self.assertFalse(DispatchJob.objects.exists())

    def test_repeated_ready_request_does_not_create_another_job(self):
        mark_order_ready(order_id=self.order.pk, restaurant=self.restaurant)

        with self.assertRaisesMessage(ValueError, "Only accepted orders can be marked ready."):
            mark_order_ready(order_id=self.order.pk, restaurant=self.restaurant)
        self.assertEqual(DispatchJob.objects.count(), 1)

    def test_job_insert_failure_rolls_back_ready_status(self):
        DispatchJob.objects.create(order=self.order)

        with self.assertRaises(IntegrityError):
            mark_order_ready(order_id=self.order.pk, restaurant=self.restaurant)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.ACCEPTED)
        self.assertEqual(DispatchJob.objects.count(), 1)


@skipUnless(connection.vendor == "postgresql", "Run concurrent order creation on PostgreSQL.")
class ConcurrentOrderTests(TransactionTestCase):
    def test_concurrent_retries_create_one_order(self):
        customer = User.objects.create_user(username="buyer")
        owner = User.objects.create_user(username="kitchen", role=User.Role.RESTAURANT)
        restaurant = Restaurant.objects.create(owner=owner)
        start = Barrier(2)

        def place_order():
            try:
                start.wait(timeout=5)
                return create_order(
                    customer=customer, restaurant=restaurant,
                    total=Decimal("250.00"), idempotency_key="lunch",
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(place_order), pool.submit(place_order)
            first_order, first_created = first.result(timeout=10)
            second_order, second_created = second.result(timeout=10)

        self.assertNotEqual(first_created, second_created)
        self.assertEqual(first_order.pk, second_order.pk)
        self.assertEqual(Order.objects.count(), 1)
