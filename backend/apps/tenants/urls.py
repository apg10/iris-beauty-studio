"""URL configuration for apps.tenants."""

from django.urls import include, path
from rest_framework import routers

from .views import LocationViewSet, TenantSelectionView, TenantSettingsViewSet

router = routers.DefaultRouter()
router.register("locations", LocationViewSet, basename="location")

app_name = "tenants"

urlpatterns = [
    path("", include(router.urls)),
    path("preferences/tenant/", TenantSelectionView.as_view(), name="tenant-selection"),
    path(
        "tenant/settings/",
        TenantSettingsViewSet.as_view(
            {"get": "retrieve", "patch": "partial_update"}
        ),
        name="tenant-settings",
    ),
]
