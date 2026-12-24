from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless

from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase, TransactionTestCase

from .models import Order, OrderStatus, Restaurant, User
from .orders import IdempotencyConflict, create_order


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
