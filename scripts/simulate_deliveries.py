"""Run synthetic deliveries against a test API with its dispatch worker running."""

import argparse
import hmac
import json
import os
from concurrent.futures import ThreadPoolExecutor
from random import uniform
from statistics import median
from time import monotonic, sleep, time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    args = parser.parse_args()
    secret = os.environ.get("PAYMENT_WEBHOOK_SECRET", "").encode()
    if not secret or args.orders < 1 or not 1 <= args.riders <= 10000:
        parser.error("Set PAYMENT_WEBHOOK_SECRET and use positive orders and 1 to 10000 riders.")

    def api(path, *, actor=None, body=None, headers=None):
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        request_headers = dict(headers or {})
        if actor:
            request_headers["Authorization"] = "Bearer " + actor["token"]
        if data is not None:
            request_headers["Content-Type"] = "application/json"
        request = Request(args.base_url.rstrip("/") + path, data=data, headers=request_headers)
        with urlopen(request, timeout=15) as response:
            return json.load(response)

    # Spread out test runs to reduce competition from riders left online by earlier runs.
    near = {"lat": uniform(19, 27), "lng": uniform(73, 84)}
    actors = api("/api/eval/actors", body={
        "riders": args.riders, "restaurants": 1, "customers": 1, "near": near, "rider_capacity": 2,
    })
    riders = actors["riders"]
    restaurant, customer = actors["restaurants"][0], actors["customers"][0]

    def mark(order_id, actor, status):
        api(f"/api/orders/{order_id}/status", actor=actor, body={"status": status})

    def prepare_order(index):
        order = api("/api/orders", actor=customer, headers={"Idempotency-Key": str(uuid4())}, body={
            "restaurant_id": restaurant["id"], "total": 250,
            "delivery_location": {"lat": near["lat"] + 0.01 + index % 10 * 0.0003, "lng": near["lng"]},
        })
        order_id = order["id"]
        event = json.dumps({
            "id": str(uuid4()), "type": "payment.succeeded",
            "data": {"order_id": order_id, "amount": order["total"]},
        }).encode()
        timestamp = str(int(time()))
        signature = hmac.digest(secret, timestamp.encode() + b"." + event, "sha256").hex()
        api("/api/payments/webhook", body=event, headers={"X-Signature": f"t={timestamp},v1={signature}"})
        mark(order_id, restaurant, "ACCEPTED")
        return order_id

    def ready_order(order_id):
        requested_at = monotonic()
        mark(order_id, restaurant, "READY")
        return order_id, requested_at

    def send_location(item):
        index, rider = item
        api(f"/api/riders/{rider['id']}/location", actor=rider, body={
            "lat": near["lat"] + ((index + movement) % 21 - 10) * 0.0002,
            "lng": near["lng"] + ((index * 3 + movement) % 21 - 10) * 0.0002,
        })

    def accept_offers(rider):
        path = f"/api/riders/{rider['id']}/offers"
        accepted = []
        for offer in api(path, actor=rider)["offers"]:
            order_id = offer["order_id"]
            if order_id not in ready_times:
                continue
            try:
                api(f"{path}/{offer['offer_id']}/accept", actor=rider, body={})
            except HTTPError as error:
                if error.code == 409:
                    continue
                raise
            accepted.append((order_id, rider, monotonic() - ready_times[order_id]))
        return accepted

    def deliver(item):
        order_id, rider = item
        mark(order_id, rider, "PICKED_UP")
        mark(order_id, rider, "DELIVERED")

    movement = 1
    assignments, duplicates, latencies = {}, set(), []
    delivered = 0
    started = monotonic()
    with ThreadPoolExecutor(max_workers=16) as pool:
        # Prepare and pay for each order before opening the batch to dispatch.
        order_ids = list(pool.map(prepare_order, range(args.orders)))
        list(pool.map(send_location, enumerate(riders)))
        next_ping = monotonic() + 5
        ready_times = dict(pool.map(ready_order, order_ids))
        deadline = monotonic() + 120
        while delivered < args.orders and monotonic() < deadline:
            if monotonic() >= next_ping:
                movement += 1
                list(pool.map(send_location, enumerate(riders)))
                next_ping = monotonic() + 5
            to_deliver = []
            for accepted in pool.map(accept_offers, riders):
                for order_id, rider, delay in accepted:
                    if order_id in assignments:
                        if assignments[order_id] != rider["id"]:
                            duplicates.add(order_id)
                        continue
                    assignments[order_id] = rider["id"]
                    latencies.append(delay)
                    to_deliver.append((order_id, rider))
            list(pool.map(deliver, to_deliver))
            delivered += len(to_deliver)
            if delivered < args.orders:
                sleep(0.5)

    print(f"Delivered {delivered}/{args.orders} orders with {len(riders)} riders in {monotonic() - started:.2f}s.")
    print(f"Location updates: {movement * len(riders)}. Orders with two observed assigned riders: {len(duplicates)}.")
    if latencies:
        print(f"Ready to accepted: median {median(latencies):.2f}s, max {max(latencies):.2f}s.")
    return int(delivered != args.orders or bool(duplicates))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except OSError as error:
        raise SystemExit(f"Simulation stopped: {error}") from None
