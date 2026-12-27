import json
from urllib.request import Request, urlopen

from django.conf import settings

from .models import OrderStatus
from .tracking import tracking_snapshot


DESCRIBE_DELAY = "check_order_delay"
DESCRIBE_STATUS = "get_order_status"
TOOL_DESCRIPTIONS = {
    DESCRIBE_STATUS: "Read the current status and estimate for this order.",
    DESCRIBE_DELAY: "Find the current reason this order is waiting or taking longer.",
}


def choose_tool(question):
    """Use the configured model or local wording rules to choose a support tool."""
    if settings.OPENAI_API_KEY:
        request = Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps({
                "model": settings.OPENAI_SUPPORT_MODEL, "store": False,
                "instructions": (
                    "Choose the status tool for where an order is and the delay tool for why it is taking time. "
                    "The server has already selected the order. Only call a listed tool."
                ),
                "input": question,
                "tools": [
                    {"type": "function", "name": name, "description": description,
                     "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
                     "strict": True}
                    for name, description in TOOL_DESCRIPTIONS.items()
                ],
                "tool_choice": "required", "parallel_tool_calls": False, "max_output_tokens": 512,
            }).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=8) as response:
                for item in json.load(response).get("output", []):
                    if item.get("type") == "function_call" and item.get("name") in TOOL_DESCRIPTIONS:
                        return item["name"]
        except (OSError, ValueError):
            pass
    if any(word in question.casefold() for word in ("late", "delay", "long", "taking", "why")):
        return DESCRIBE_DELAY
    return DESCRIBE_STATUS


def get_order_status(status):
    estimate = status["eta_seconds"]
    detail = f" The current estimate is about {max(1, (estimate + 59) // 60)} min." if estimate else ""
    return f"Order status is {status['status']}.{detail}"


def check_order_delay(order, snapshot):
    """Turn the saved order state into a delay reason and customer message."""
    if order.status == OrderStatus.PLACED:
        if not order.paid_at:
            return "awaiting_payment", "The payment has not been confirmed yet."
        return "waiting_for_restaurant", "The restaurant has not accepted the paid order yet."
    if order.status == OrderStatus.ACCEPTED:
        return "preparing_food", "The restaurant has accepted the order and has not marked it ready."
    if order.status == OrderStatus.READY and not snapshot["rider_id"]:
        return "waiting_for_rider", "The food is ready and a rider has not accepted the order yet."
    if order.status in (OrderStatus.READY, OrderStatus.PICKED_UP):
        if snapshot["rider_location"] is None:
            return "rider_location_unavailable", "The assigned rider has no recent location update."
        if order.status == OrderStatus.READY:
            return "awaiting_pickup", "A rider has accepted the offer and has not picked up the food yet."
        return "out_for_delivery", "The rider has collected the food and has not marked it delivered yet."
    return None, f"Order status is {order.status}."


def support_answer(order, question):
    """Answer from the order already authorized by the support view."""
    tool = choose_tool(question)
    snapshot = tracking_snapshot(order)
    delay_reason, explanation = check_order_delay(order, snapshot)
    if tool == DESCRIBE_DELAY:
        answer = explanation
    else:
        answer = get_order_status(snapshot)
    return {
        "order_id": str(order.pk), "answer": answer, "delay_reason": delay_reason,
        "tool_calls": [{"name": tool}],
    }
