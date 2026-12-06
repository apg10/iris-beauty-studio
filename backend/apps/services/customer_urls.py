"""URL configuration for public Customer service catalog and availability reads."""

from django.urls import path

from apps.services.customer_views import (
    PublicCustomerAvailabilityView,
    PublicCustomerServiceCatalogView,
    PublicCustomerStaffListAPIView,
)

app_name = "customer-services"

urlpatterns = [
    path(
        "shops/<slug:tenant_slug>/services/",
        PublicCustomerServiceCatalogView.as_view(),
        name="service-catalog",
    ),
    path(
        "shops/<slug:tenant_slug>/staff/",
        PublicCustomerStaffListAPIView.as_view(),
        name="staff-list",
    ),
    path(
        "shops/<slug:tenant_slug>/availability/",
        PublicCustomerAvailabilityView.as_view(),
        name="availability",
    ),
]
