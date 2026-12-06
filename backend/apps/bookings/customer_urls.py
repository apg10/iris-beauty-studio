"""URL routes for the customer-facing booking hold API."""

from django.urls import path

from .customer_views import (
    CustomerBookingCheckoutView,
    CustomerBookingHoldView,
    CustomerBookingStatusView,
    GuestBookingHoldView,
)

app_name = "customer-bookings"

urlpatterns = [
    path(
        "shops/<slug:tenant_slug>/booking-holds/",
        CustomerBookingHoldView.as_view(),
        name="customer-booking-hold",
    ),
    path(
        "shops/<slug:tenant_slug>/bookings/hold/",
        GuestBookingHoldView.as_view(),
        name="customer-guest-booking-hold",
    ),
    path(
        "shops/<slug:tenant_slug>/bookings/hold/<int:hold_id>/pay/",
        CustomerBookingCheckoutView.as_view(),
        name="customer-booking-checkout",
    ),
    path(
        "shops/<slug:tenant_slug>/bookings/hold/<int:hold_id>/status/",
        CustomerBookingStatusView.as_view(),
        name="customer-booking-status",
    ),
]
