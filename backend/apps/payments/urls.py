"""URL routes for payment intent and manual payment API."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    BookingHoldIntentViewSet,
    ManualPaymentViewSet,
    PaymentAdminViewSet,
    stripe_webhook,
)

router = DefaultRouter()
router.register(
    "admin/payments/booking-holds",
    BookingHoldIntentViewSet,
    basename="admin-payment-intent",
)
router.register(
    "admin/payments",
    PaymentAdminViewSet,
    basename="admin-payments",
)

app_name = "payments"
urlpatterns = [
    path(
        "admin/payments/manual/",
        ManualPaymentViewSet.as_view({"post": "create"}),
        name="admin-manual-payment",
    ),
    path("", include(router.urls)),
    path("webhook/stripe/", stripe_webhook, name="stripe-webhook"),
]
