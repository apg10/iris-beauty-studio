"""URL routes for the tenant-scoped booking operator API."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import BookingHoldViewSet, BookingViewSet

router = DefaultRouter()
router.register("booking-holds", BookingHoldViewSet, basename="admin-booking-hold")
router.register("bookings", BookingViewSet, basename="admin-booking")

app_name = "bookings"
urlpatterns = [path("", include(router.urls))]
