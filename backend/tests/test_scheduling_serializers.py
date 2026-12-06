"""Focused tenant and range tests for scheduling serializers."""

from datetime import time
from types import SimpleNamespace

from django.test import TestCase

from apps.availability.models import StaffSchedule
from apps.availability.serializers import (
    ScheduleBreakSerializer,
    StaffScheduleSerializer,
)
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class SchedulingSerializerTestCase(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Main Shop", slug="serializer-main")
        self.other_tenant = Tenant.objects.create(name="Other Shop", slug="serializer-other")
        self.location = Location.objects.create(tenant=self.tenant, name="Main Location")
        self.other_location = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Location",
        )
        self.staff_member = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Main Barber",
        )
        self.other_staff_member = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
        )
        self.request = SimpleNamespace(tenant=self.tenant)
        self.schedule = StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            weekday=0,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

    def schedule_serializer(self, data, **kwargs):
        return StaffScheduleSerializer(
            data=data,
            context={"request": self.request},
            **kwargs,
        )

    def test_schedule_tenant_is_server_assigned(self):
        serializer = self.schedule_serializer(
            {
                "tenant_id": self.other_tenant.pk,
                "staff_member_id": self.staff_member.pk,
                "location_id": self.location.pk,
                "weekday": 1,
                "start_time": "10:00",
                "end_time": "18:00",
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        schedule = serializer.save()

        self.assertEqual(schedule.tenant, self.tenant)

    def test_cross_tenant_staff_is_rejected(self):
        serializer = self.schedule_serializer(
            {
                "staff_member_id": self.other_staff_member.pk,
                "location_id": self.location.pk,
                "weekday": 1,
                "start_time": "10:00",
                "end_time": "18:00",
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("staff_member_id", serializer.errors)

    def test_cross_tenant_location_is_rejected(self):
        serializer = self.schedule_serializer(
            {
                "staff_member_id": self.staff_member.pk,
                "location_id": self.other_location.pk,
                "weekday": 1,
                "start_time": "10:00",
                "end_time": "18:00",
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("location_id", serializer.errors)

    def test_schedule_update_keeps_tenant(self):
        serializer = StaffScheduleSerializer(
            self.schedule,
            data={"tenant_id": self.other_tenant.pk, "start_time": "10:00"},
            partial=True,
            context={"request": self.request},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        schedule = serializer.save()

        self.assertEqual(schedule.tenant, self.tenant)

    def test_break_parent_is_read_only_and_range_is_checked(self):
        other_schedule = StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        serializer = ScheduleBreakSerializer(
            data={
                "schedule_id": other_schedule.pk,
                "start_time": "08:00",
                "end_time": "10:00",
            },
            context={"request": self.request, "schedule": self.schedule},
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("start_time", serializer.errors)

        serializer = ScheduleBreakSerializer(
            data={
                "schedule_id": other_schedule.pk,
                "start_time": "10:00",
                "end_time": "11:00",
            },
            context={"request": self.request, "schedule": self.schedule},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        break_ = serializer.save()

        self.assertEqual(break_.schedule, self.schedule)
