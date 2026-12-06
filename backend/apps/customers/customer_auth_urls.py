"""URL configuration for Customer magic-link authentication endpoints."""

from django.urls import path

from apps.customers.customer_auth_views import (
    MagicLinkConsumeView,
    MagicLinkRequestView,
    SessionProbeView,
)

app_name = "customer-auth"

urlpatterns = [
    path(
        "shops/<slug:tenant_slug>/auth/magic-link/",
        MagicLinkRequestView.as_view(),
        name="magic-link-request",
    ),
    path(
        "shops/<slug:tenant_slug>/auth/magic-link/consume/",
        MagicLinkConsumeView.as_view(),
        name="magic-link-consume",
    ),
    path(
        "shops/<slug:tenant_slug>/auth/session/",
        SessionProbeView.as_view(),
        name="session-probe",
    ),
]
