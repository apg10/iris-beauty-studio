"""URL resolution tests for the Staff Scheduling API."""

from django.test import SimpleTestCase
from django.urls import resolve

from apps.availability.views import ScheduleBreakViewSet, StaffScheduleViewSet


class SchedulingURLTestCase(SimpleTestCase):
    def test_schedule_routes_resolve(self):
        match = resolve("/api/schedules/123/")

        self.assertIs(match.func.cls, StaffScheduleViewSet)
        self.assertEqual(match.kwargs["pk"], "123")

    def test_nested_break_routes_resolve_with_parent_schedule(self):
        match = resolve("/api/schedules/123/breaks/")

        self.assertIs(match.func.cls, ScheduleBreakViewSet)
        self.assertEqual(match.kwargs["schedule_pk"], 123)
