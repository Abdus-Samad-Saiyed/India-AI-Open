"""Contract smoke tests; never claim to test unimplemented business logic."""
import hmac
import json
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from .auth import issue_token
from .models import DispatchJob, PaymentEvent, Restaurant, Rider, RiderLocation, User
from .orders import record_payment


class ContractTests(SimpleTestCase):
    def post(self, url, data=None, **headers):
        return self.client.post(
            url, data=json.dumps(data if data is not None else {}),
            content_type="application/json", **headers,
        )

    def assert_status(self, response, status=200):
        self.assertEqual(response.status_code, status)

    def test_health(self):
        self.assert_status(self.client.get("/api/health"))

    def test_workbench_shows_test_provisioning_only_when_enabled(self):
        with override_settings(EVAL_ENABLED=False):
            response = self.client.get("/")
        self.assertContains(response, "Tomato test page")
        self.assertNotContains(response, "Create test actors")
        with override_settings(EVAL_ENABLED=True):
            self.assertContains(self.client.get("/"), "Create test actors")

    def test_workbench_batch_demo_requires_both_flags(self):
        for eval_enabled, batching_enabled in ((True, False), (False, True), (True, True)):
            with self.subTest(eval_enabled=eval_enabled, batching_enabled=batching_enabled):
                with override_settings(EVAL_ENABLED=eval_enabled, ROUTE_BATCHING_ENABLED=batching_enabled):
                    response = self.client.get("/")
                if eval_enabled and batching_enabled:
                    self.assertContains(response, "Run two-order demo")
                else:
                    self.assertNotContains(response, "Run two-order demo")

    @override_settings(EVAL_ENABLED=False)
    def test_evaluation_disabled(self):
        self.assert_status(self.post("/api/eval/actors"), 404)

    @override_settings(DEBUG=False)
    def test_trailing_slash_is_not_a_route(self):
        response = self.client.get("/api/orders/order-1/")
        self.assert_status(response, 404)
        self.assertEqual(response.json()["error"]["code"], "NOT_FOUND")

    def test_wrong_method_and_malformed_body(self):
        response = self.client.get("/api/orders")
        self.assert_status(response, 405)
        self.assertEqual(response["Allow"], "POST")
        with override_settings(EVAL_ENABLED=True):
            response = self.client.post("/api/eval/actors", data="{", content_type="application/json")
        self.assert_status(response, 400)

    def test_docs_cover_all_contract_paths(self):
        response = self.client.get("/docs")
        self.assert_status(response)
        document = response.json()
        self.assertEqual(document["openapi"], "3.0.3")
        expected = {
            "/docs": "get",
            "/api/orders": "post",
            "/api/orders/{id}": "get",
            "/api/orders/{id}/status": "post",
            "/api/orders/{id}/track": "get",
            "/api/riders/{id}/location": "post",
            "/api/riders/{id}/offers": "get",
            "/api/riders/{id}/offers/{offerId}/accept": "post",
            "/api/eval/actors": "post",
            "/api/payments/webhook": "post",
            "/api/support/ask": "post",
        }
        for route, method in expected.items():
            self.assertIn(method, document["paths"][route])
        self.assertEqual(self.client.get("/openapi.json").json(), document)
        track = document["paths"]["/api/orders/{id}/track"]["get"]
        self.assertIn("text/event-stream", track["responses"]["200"]["content"])
        for route in ("/api/riders/{id}/location", "/api/support/ask"):
            limited = document["paths"][route]["post"]["responses"]["429"]
            self.assertIn("Retry-After", limited["headers"])


class ActorTests(TestCase):
    @override_settings(EVAL_ENABLED=True)
    def test_eval_actors_and_authenticated_location(self):
        response = self.client.post("/api/eval/actors", {
            "riders": 2, "restaurants": 1, "customers": 1,
            "near": {"lat": 28.6, "lng": 77.2}, "rider_capacity": 2,
        }, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(set(data), {"riders", "restaurants", "customers"})
        self.assertEqual([len(data[group]) for group in data], [2, 1, 1])
        rider, other_rider = data["riders"]
        self.assertEqual(set(rider), {"id", "token", "capacity"})
        self.assertEqual(rider["capacity"], 2)
        self.assertEqual(set(data["restaurants"][0]), {"id", "token"})
        self.assertEqual(set(data["customers"][0]), {"id", "token"})
        self.assertEqual(Restaurant.objects.get(pk=data["restaurants"][0]["id"]).lat, 28.6)
        route = f"/api/riders/{rider['id']}/location"
        body = {"lat": 28.7, "lng": 77.25}
        response = self.client.post(route, body, content_type="application/json")
        self.assertEqual(response.status_code, 401)
        response = self.client.post(
            route, body, content_type="application/json",
            headers={"Authorization": f"Bearer {other_rider['token']}"},
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            route, body, content_type="application/json",
            headers={"Authorization": f"Bearer {rider['token']}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["rider_id"], rider["id"])
        self.assertEqual(RiderLocation.objects.get(rider_id=rider["id"]).lat, 28.7)
        response = self.client.post(
            route, {"lat": 100, "lng": 77}, content_type="application/json",
            headers={"Authorization": f"Bearer {rider['token']}"},
        )
        self.assertEqual(response.status_code, 400)

    def test_login_uses_account_role_and_profile_id(self):
        user = User.objects.create_user(username="rider", password="test-password", role=User.Role.RIDER)
        rider = Rider.objects.create(owner=user)
        response = self.client.post(
            "/api/token", {"username": "rider", "password": "test-password"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], str(rider.pk))
        self.assertEqual(response.json()["role"], User.Role.RIDER)
        user.is_active = False
        user.save(update_fields=["is_active"])
        response = self.client.post(
            f"/api/riders/{rider.pk}/location", {"lat": 0, "lng": 0},
            content_type="application/json", headers={"Authorization": f"Bearer {issue_token(user)}"},
        )
        self.assertEqual(response.status_code, 401)

    @patch("api.views.time", return_value=6007)
    def test_location_rate_limit_is_per_rider_and_resets(self, clock):
        owner = User.objects.create_user(username="frequent-rider", role=User.Role.RIDER)
        rider = Rider.objects.create(owner=owner)
        other = User.objects.create_user(username="other-rider", role=User.Role.RIDER)
        other_rider = Rider.objects.create(owner=other)
        token = issue_token(owner)
        route = f"/api/riders/{rider.pk}/location"
        for _ in range(60):
            response = self.client.post(
                route, {"lat": 28.6, "lng": 77.2}, content_type="application/json",
                headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(response.status_code, 200)

        update = {"lat": 28.7, "lng": 77.2}
        response = self.client.post(
            route, update, content_type="application/json", headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"]["code"], "RATE_LIMITED")
        self.assertEqual(response["Retry-After"], "53")
        self.assertEqual(RiderLocation.objects.get(rider=rider).lat, 28.6)
        response = self.client.post(
            f"/api/riders/{other_rider.pk}/location", update, content_type="application/json",
            headers={"Authorization": f"Bearer {issue_token(other)}"},
        )
        self.assertEqual(response.status_code, 200)

        clock.return_value = 6060
        response = self.client.post(
            route, update, content_type="application/json", headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(RiderLocation.objects.get(rider=rider).lat, 28.7)


class OrderApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer = User.objects.create_user(username="order-buyer")
        cls.other = User.objects.create_user(username="other-buyer")
        cls.owner = User.objects.create_user(username="order-kitchen", role=User.Role.RESTAURANT)
        cls.restaurant = Restaurant.objects.create(owner=cls.owner)

    def post(self, path, body, user, **headers):
        return self.client.post(
            path, body, content_type="application/json",
            headers={"Authorization": f"Bearer {issue_token(user)}", **headers},
        )

    def place(self, **changes):
        return self.post(
            "/api/orders", {"restaurant_id": str(self.restaurant.pk), "total": 250, **changes},
            self.buyer, **{"Idempotency-Key": "lunch"},
        )

    def test_order_replay_and_visibility(self):
        first = self.place()
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json()["status"], "PLACED")
        replay = self.place()
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(self.place(total=255).status_code, 409)
        self.assertEqual(self.place(delivery_location={"lat": 1, "lng": 1}).status_code, 409)
        route = first["Location"]
        self.assertEqual(self.client.get(route).status_code, 401)
        response = self.client.get(route, headers={"Authorization": f"Bearer {issue_token(self.other)}"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.client.get(route, headers={"Authorization": f"Bearer {issue_token(self.owner)}"}).json(),
            first.json(),
        )

    def test_acceptance_and_ready_follow_paid_order(self):
        first = self.place()
        route = first["Location"] + "/status"
        order_id = first.json()["id"]
        self.assertEqual(self.post(route, {"status": "READY"}, self.owner).status_code, 409)
        self.assertEqual(self.post(route, {"status": "ACCEPTED"}, self.owner).status_code, 409)
        record_payment(order_id=order_id, event_id="api-event", amount=Decimal("250"))
        self.assertEqual(self.post(route, {"status": "ACCEPTED"}, self.owner).status_code, 200)
        self.assertEqual(self.post(route, {"status": "CANCELLED"}, self.buyer).status_code, 409)
        self.assertEqual(self.post(route, {"status": "READY"}, self.owner).json()["status"], "READY")
        self.assertTrue(DispatchJob.objects.filter(order_id=order_id).exists())
        admin = User.objects.create_user(username="ops", role=User.Role.ADMIN)
        self.assertEqual(self.post(route, {"status": "CANCELLED"}, admin).json()["status"], "CANCELLED")
        self.assertFalse(DispatchJob.objects.filter(order_id=order_id).exists())

    def test_missing_key_and_malformed_json(self):
        response = self.post("/api/orders", {"total": 250}, self.buyer)
        self.assertEqual(response.json()["error"]["code"], "INVALID_REQUEST")
        response = self.client.post(
            "/api/orders", "{", content_type="application/json",
            headers={"Authorization": f"Bearer {issue_token(self.buyer)}", "Idempotency-Key": "bad"},
        )
        self.assertEqual(response.status_code, 400)

    @override_settings(PAYMENT_WEBHOOK_SECRET="unit-test-payment-secret")
    def test_signed_payment_rejects_forgery_expiry_and_replay(self):
        order = self.place().json()
        raw = json.dumps({
            "id": "provider-event", "type": "payment.succeeded",
            "data": {"order_id": order["id"], "amount": 250},
        }).encode()
        now = int(timezone.now().timestamp())

        def post_payment(timestamp, signed_body, body=raw):
            digest = hmac.digest(
                b"unit-test-payment-secret", str(timestamp).encode() + b"." + signed_body, "sha256",
            ).hex()
            return self.client.post(
                "/api/payments/webhook", body, content_type="application/json",
                headers={"X-Signature": f"t={timestamp},v1={digest}"},
            )

        self.assertEqual(post_payment(now, raw, raw + b" ").status_code, 401)
        self.assertEqual(post_payment(now - 301, raw).status_code, 401)
        self.assertFalse(PaymentEvent.objects.exists())
        self.assertTrue(post_payment(now, raw).json()["processed"])
        self.assertEqual(post_payment(now, raw).status_code, 409)
        self.assertEqual(PaymentEvent.objects.count(), 1)
        response = self.post(f"/api/orders/{order['id']}/status", {"status": "ACCEPTED"}, self.owner)
        self.assertEqual(response.json()["status"], "ACCEPTED")

    @override_settings(OPENAI_API_KEY="")
    def test_support_uses_saved_order_and_checks_ownership(self):
        order = self.place().json()
        question = {"order_id": order["id"], "question": "Why is it taking so long?"}
        response = self.post("/api/support/ask", question, self.buyer)
        self.assertEqual(response.json()["delay_reason"], "awaiting_payment")
        self.assertEqual(response.json()["tool_calls"], [{"name": "check_order_delay"}])
        record_payment(order_id=order["id"], event_id="support-payment", amount=Decimal("250"))
        self.assertEqual(
            self.post("/api/support/ask", question, self.buyer).json()["delay_reason"], "waiting_for_restaurant",
        )
        self.assertEqual(self.post("/api/support/ask", question, self.other).status_code, 404)

    @patch("api.views.support_answer", return_value={"answer": "Order status is PLACED."})
    @patch("api.views.time", return_value=6007)
    def test_support_rate_limit_prevents_extra_tool_calls(self, clock, answer):
        order = self.place().json()
        question = {"order_id": order["id"], "question": "Where is my order?"}
        for _ in range(20):
            self.assertEqual(self.post("/api/support/ask", question, self.buyer).status_code, 200)

        second = self.post(
            "/api/orders", {"restaurant_id": str(self.restaurant.pk), "total": 250},
            self.buyer, **{"Idempotency-Key": "dinner"},
        ).json()
        question["order_id"] = second["id"]
        response = self.post("/api/support/ask", question, self.buyer)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "53")
        self.assertEqual(answer.call_count, 20)

        clock.return_value = 6060
        self.assertEqual(self.post("/api/support/ask", question, self.buyer).status_code, 200)
        self.assertEqual(answer.call_count, 21)

    @override_settings(OPENAI_API_KEY="unit-test-key")
    @patch("api.support.urlopen")
    def test_support_runs_model_selected_tool_with_server_order(self, urlopen):
        order = self.place().json()
        urlopen.return_value = BytesIO(json.dumps({
            "output": [{"type": "function_call", "name": "get_order_status",
                        "arguments": '{"order_id":"ignored"}'}],
        }).encode())
        response = self.post(
            "/api/support/ask", {"order_id": order["id"], "question": "Where is my order?"}, self.buyer,
        )
        self.assertEqual(response.json()["answer"], "Order status is PLACED.")
        self.assertEqual(response.json()["order_id"], order["id"])
        upstream = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(upstream["tool_choice"], "required")
        self.assertNotIn(order["id"], upstream["input"])
