"""Match each public URL to its Django handler."""

from django.urls import path

from api import views
from api.documentation import openapi

urlpatterns = [
    path("", views.workbench, name="workbench"),
    path("api/health", views.health, name="health"),
    path("api/admin/dispatch", views.dispatch_summary, name="dispatch-summary"),
    path("api/token", views.login, name="token"),
    path("api/orders", views.create_order, name="create-order"),
    path("api/orders/<str:order_id>", views.get_order, name="get-order"),
    path("api/orders/<str:order_id>/status", views.update_status, name="update-status"),
    path("api/orders/<str:order_id>/track", views.track_order, name="track-order"),
    path("api/riders/<str:rider_id>/location", views.update_location, name="update-location"),
    path("api/riders/<str:rider_id>/offers", views.list_offers, name="list-offers"),
    path(
        "api/riders/<str:rider_id>/offers/<str:offer_id>/accept",
        views.accept_offer,
        name="accept-offer",
    ),
    path("api/payments/webhook", views.payment_webhook, name="payment-webhook"),
    path("api/support/ask", views.ask_support, name="ask-support"),
    path("api/eval/actors", views.create_actors, name="create-actors"),
    path("docs", openapi, name="docs"),
    path("openapi.json", openapi, name="openapi"),
]


def handler404(request, exception):
    return views.error_response("Endpoint not found.", code="NOT_FOUND", status=404)


def handler400(request, exception):
    return views.error_response("Invalid request.", code="BAD_REQUEST", status=400)


def handler500(request):
    return views.error_response("Unexpected server error.", code="INTERNAL_ERROR", status=500)
