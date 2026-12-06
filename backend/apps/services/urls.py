"""URL configuration for the service catalog API."""

from django.urls import include, path
from rest_framework import routers

from apps.services.views import ServiceCategoryViewSet, ServiceViewSet

app_name = "services"

router = routers.DefaultRouter()
router.register("categories", ServiceCategoryViewSet, basename="service-category")
router.register("services", ServiceViewSet, basename="service")

urlpatterns = [
    path("", include(router.urls)),
]
