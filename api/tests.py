"""Contract smoke tests; never claim to test unimplemented business logic."""
import json

from django.test import SimpleTestCase, TestCase, override_settings

from .auth import issue_token
from .models import Restaurant, Rider, RiderLocation, User


class ContractTests(SimpleTestCase):
    def post(self, url, data=None, **headers):
        return self.client.post(
            url, data=json.dumps(data if data is not None else {}),
            content_type="application/json", **headers,
        )

    def assert_stub(self, response, status=200):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response["X-Tomato-Mode"], "stub")

    def test_health(self):
        self.assert_stub(self.client.get("/api/health"))

    def test_create_order(self):
        response = self.post("/api/orders", {"total": 120}, HTTP_IDEMPOTENCY_KEY="test-1")
        self.assert_stub(response, 201)
        self.assertEqual(set(response.json()), {"id", "status", "total"})
        self.assertEqual(response.json()["status"], "PLACED")
        self.assertEqual(response.json()["total"], 120)
        self.assertEqual(response["Location"], f"/api/orders/{response.json()['id']}")

    def test_missing_idempotency_key(self):
        response = self.post("/api/orders")
        self.assert_stub(response, 400)
        self.assertEqual(response.json()["error"]["code"], "INVALID_REQUEST")

    def test_mock_order_id_is_deterministic(self):
        first = self.post("/api/orders", HTTP_IDEMPOTENCY_KEY="same-key")
        second = self.post("/api/orders", HTTP_IDEMPOTENCY_KEY="same-key")
        other = self.post("/api/orders", HTTP_IDEMPOTENCY_KEY="different-key")
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertNotEqual(first.json()["id"], other.json()["id"])

    def test_order_read(self):
        response = self.client.get("/api/orders/order-1")
        self.assert_stub(response)
        self.assertEqual(response.json()["id"], "order-1")

    def test_status(self):
        response = self.post("/api/orders/order-1/status", {"status": "READY"})
        self.assert_stub(response)
        self.assertEqual(response.json()["status"], "READY")
        self.assert_stub(self.post("/api/orders/order-1/status", {"status": "UNKNOWN"}), 400)

    def test_offers(self):
        response = self.client.get("/api/riders/rider-1/offers")
        self.assert_stub(response)
        self.assertEqual(set(response.json()), {"offers"})
        self.assertEqual(set(response.json()["offers"][0]), {"offer_id", "order_id"})

    def test_accept_offer(self):
        response = self.post("/api/riders/rider-1/offers/offer-1/accept")
        self.assert_stub(response)
        self.assertEqual(response.json()["offer_id"], "offer-1")

    def test_accept_empty_body(self):
        response = self.client.generic("POST", "/api/riders/rider-1/offers/offer-1/accept")
        self.assert_stub(response)

    def test_track(self):
        response = self.client.get("/api/orders/order-1/track")
        self.assert_stub(response)
        self.assertTrue(response.streaming)
        self.assertTrue(response["Content-Type"].startswith("text/event-stream"))
        event = b"".join(response.streaming_content).decode()
        self.assertTrue(event.startswith("event: tracking\ndata: "))
        self.assertTrue(event.endswith("\n\n"))
        payload = json.loads(event.splitlines()[1][6:])
        self.assertEqual(payload["id"], "order-1")
        self.assertIn("eta_seconds", payload)

    def test_payment_is_explicitly_unprocessed(self):
        event = {"id": "evt-1", "type": "payment.succeeded",
                 "data": {"order_id": "order-1", "amount": 250}}
        self.assert_stub(self.post("/api/payments/webhook", event), 400)
        response = self.post("/api/payments/webhook", event, HTTP_X_SIGNATURE="stub")
        self.assert_stub(response)
        self.assertFalse(response.json()["processed"])

    def test_support_refuses_to_invent_data(self):
        response = self.post("/api/support/ask",
                             {"order_id": "order-1", "question": "Where is my order?"})
        self.assert_stub(response)
        self.assertIsNone(response.json()["delay_reason"])
        self.assertEqual(response.json()["tool_calls"], [])

    @override_settings(EVAL_ENABLED=False)
    def test_evaluation_disabled(self):
        self.assert_stub(self.post("/api/eval/actors"), 404)

    @override_settings(DEBUG=False)
    def test_trailing_slash_is_not_a_route(self):
        response = self.client.get("/api/orders/order-1/")
        self.assert_stub(response, 404)
        self.assertEqual(response.json()["error"]["code"], "NOT_FOUND")

    def test_wrong_method_and_malformed_body(self):
        response = self.client.get("/api/orders")
        self.assert_stub(response, 405)
        self.assertEqual(response["Allow"], "POST")
        response = self.client.post("/api/orders", data="{", content_type="application/json",
                                    HTTP_IDEMPOTENCY_KEY="bad")
        self.assert_stub(response, 400)

    def test_docs_cover_all_contract_paths(self):
        response = self.client.get("/docs")
        self.assert_stub(response)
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
