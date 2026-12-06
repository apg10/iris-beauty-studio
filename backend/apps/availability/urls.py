"""URL configuration for the Staff Scheduling API (TASK-015)."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.availability.views import (
    BlockedTimeViewSet,
    ScheduleBreakViewSet,
    StaffScheduleViewSet,
)

app_name = "availability"

# Parent router — schedules endpoint
router = DefaultRouter()
router.register("schedules", StaffScheduleViewSet, basename="staff-schedule")
router.register("blocked-times", BlockedTimeViewSet, basename="blocked-time")

# Nested breaks route: /api/schedules/<pk>/breaks/
# Standard DRF way: use path(include) instead of nested router to avoid parameter collision.
nested_router = DefaultRouter()
nested_router.register(
    r"breaks", ScheduleBreakViewSet, basename="schedule-break"
)

urlpatterns = [
    # Parent schedules
    path("", include(router.urls)),
    # Nested breaks scoped to the parent schedule.
    path("schedules/<int:schedule_pk>/", include(nested_router.urls)),
]
