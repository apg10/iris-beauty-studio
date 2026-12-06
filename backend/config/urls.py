"""URL configuration for config project."""

from django.contrib import admin
from django.urls import include, path

from config.health import healthz, readyz

urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz/", healthz),
    path("readyz/", readyz),
    # Include APP-level routes — must come after global urls.
    path("api/", include("apps.tenants.urls")),
    path("api/", include("apps.accounts.urls")),
    path("api/services/", include("apps.services.urls")),
    path(
        "api/customer/",
        include(("apps.services.customer_urls", "customer-services"), namespace="customer-services"),
    ),
    # Customer magic-link auth API.
    path(
        "api/customer/",
        include(("apps.customers.customer_auth_urls", "customer-auth"), namespace="customer-auth"),
    ),
    # Customer booking hold API.
    path(
        "api/customer/",
        include(("apps.bookings.customer_urls", "customer-bookings"), namespace="customer-bookings"),
    ),
    # Availability scheduling API (TASK-015). Includes the router at api/schedules/ via its own urls.py.
    path("api/", include(("apps.availability.urls", "availability"), namespace="scheduling")),
    path("api/admin/", include(("apps.bookings.urls", "bookings"), namespace="bookings")),
    # Payment intent API — mounted after booking routes so hold_id capture is unambiguous.
    path("api/", include(("apps.payments.urls", "payments"), namespace="payments")),
]
