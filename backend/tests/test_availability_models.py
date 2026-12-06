"""Tests for PDF-aligned availability models."""

from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.availability.models import (
    BlockedTime,
    LocationClosure,
    ScheduleBreak,
    StaffSchedule,
)
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class AvailabilityModelTestCase(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop",
            slug="availability-main",
            legal_name="Main Shop LLC",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="availability-other",
            legal_name="Other Shop LLC",
        )
        self.location = Location.objects.create(
            tenant=self.tenant,
            name="Main Location",
        )
        self.other_location = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Location",
        )
        self.staff_member = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alex Barber",
            is_bookable=True,
        )
        self.other_staff_member = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
            is_bookable=True,
        )
        self.user = get_user_model().objects.create_user(
            email="owner@example.com",
            password="password123",
        )

    def create_schedule(self, **overrides):
        data = {
            "tenant": self.tenant,
            "staff_member": self.staff_member,
            "location": self.location,
            "weekday": StaffSchedule.Weekday.MONDAY,
            "start_time": time(9, 0),
            "end_time": time(17, 0),
        }
        data.update(overrides)
        return StaffSchedule.objects.create(**data)

    def test_staff_schedule_create_and_str(self):
        schedule = self.create_schedule()

        self.assertEqual(schedule.weekday, StaffSchedule.Weekday.MONDAY)
        self.assertEqual(schedule.location, self.location)
        self.assertTrue(schedule.is_active)
        self.assertIn("Alex Barber", str(schedule))
        self.assertIn("Main Location", str(schedule))

    def test_staff_schedule_allows_split_shifts_same_day(self):
        self.create_schedule(end_time=time(12, 0))
        afternoon = self.create_schedule(start_time=time(13, 0), end_time=time(17, 0))

        self.assertEqual(afternoon.weekday, StaffSchedule.Weekday.MONDAY)

    def test_staff_schedule_time_range_validation(self):
        schedule = StaffSchedule(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            weekday=StaffSchedule.Weekday.TUESDAY,
            start_time=time(17, 0),
            end_time=time(9, 0),
        )

        with self.assertRaises(ValidationError) as ctx:
            schedule.full_clean()

        self.assertIn("end_time", ctx.exception.error_dict)

    def test_staff_schedule_staff_tenant_validation(self):
        schedule = StaffSchedule(
            tenant=self.tenant,
            staff_member=self.other_staff_member,
            location=self.location,
            weekday=StaffSchedule.Weekday.TUESDAY,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

        with self.assertRaises(ValidationError) as ctx:
            schedule.full_clean()

        self.assertIn("staff_member", ctx.exception.error_dict)

    def test_staff_schedule_location_tenant_validation(self):
        schedule = StaffSchedule(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.other_location,
            weekday=StaffSchedule.Weekday.TUESDAY,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

        with self.assertRaises(ValidationError) as ctx:
            schedule.full_clean()

        self.assertIn("location", ctx.exception.error_dict)

    def test_schedule_break_create_and_str(self):
        schedule = self.create_schedule()
        break_ = ScheduleBreak.objects.create(
            schedule=schedule,
            start_time=time(12, 0),
            end_time=time(13, 0),
            label="Lunch",
        )

        self.assertEqual(break_.label, "Lunch")
        self.assertIn("Lunch", str(break_))

    def test_schedule_break_label_defaults_blank(self):
        schedule = self.create_schedule()
        break_ = ScheduleBreak.objects.create(
            schedule=schedule,
            start_time=time(12, 0),
            end_time=time(13, 0),
        )

        self.assertEqual(break_.label, "")

    def test_multiple_breaks_per_schedule_allowed(self):
        schedule = self.create_schedule()
        first = ScheduleBreak.objects.create(
            schedule=schedule,
            start_time=time(12, 0),
            end_time=time(13, 0),
        )
        second = ScheduleBreak.objects.create(
            schedule=schedule,
            start_time=time(15, 0),
            end_time=time(15, 15),
        )

        self.assertNotEqual(first.pk, second.pk)

    def test_schedule_break_must_fit_schedule(self):
        schedule = self.create_schedule()
        break_ = ScheduleBreak(
            schedule=schedule,
            start_time=time(8, 0),
            end_time=time(10, 0),
        )

        with self.assertRaises(ValidationError) as ctx:
            break_.full_clean()

        self.assertIn("start_time", ctx.exception.error_dict)

    def test_schedule_break_time_range_validation(self):
        schedule = self.create_schedule()
        break_ = ScheduleBreak(
            schedule=schedule,
            start_time=time(13, 0),
            end_time=time(12, 0),
        )

        with self.assertRaises(ValidationError) as ctx:
            break_.full_clean()

        self.assertIn("end_time", ctx.exception.error_dict)

    def test_schedule_break_cascade_delete(self):
        schedule = self.create_schedule()
        break_ = ScheduleBreak.objects.create(
            schedule=schedule,
            start_time=time(12, 0),
            end_time=time(13, 0),
        )
        schedule.delete()

        self.assertFalse(ScheduleBreak.objects.filter(pk=break_.pk).exists())

    def test_blocked_time_create_for_location(self):
        start = timezone.now()
        blocked = BlockedTime.objects.create(
            tenant=self.tenant,
            location=self.location,
            start_at=start,
            end_at=start + timedelta(hours=2),
            reason="Maintenance",
            created_by=self.user,
        )

        self.assertIsNone(blocked.staff_member)
        self.assertEqual(blocked.location, self.location)
        self.assertEqual(blocked.created_by, self.user)
        self.assertIn("Main Location", str(blocked))

    def test_blocked_time_create_for_staff(self):
        start = timezone.now()
        blocked = BlockedTime.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            start_at=start,
            end_at=start + timedelta(hours=2),
            reason="Personal",
            created_by=self.user,
        )

        self.assertEqual(blocked.staff_member, self.staff_member)

    def test_blocked_time_requires_valid_range(self):
        start = timezone.now()
        blocked = BlockedTime(
            tenant=self.tenant,
            location=self.location,
            start_at=start,
            end_at=start,
            created_by=self.user,
        )

        with self.assertRaises(ValidationError) as ctx:
            blocked.full_clean()

        self.assertIn("end_at", ctx.exception.error_dict)

    def test_blocked_time_staff_tenant_validation(self):
        start = timezone.now()
        blocked = BlockedTime(
            tenant=self.tenant,
            staff_member=self.other_staff_member,
            location=self.location,
            start_at=start,
            end_at=start + timedelta(hours=1),
            created_by=self.user,
        )

        with self.assertRaises(ValidationError) as ctx:
            blocked.full_clean()

        self.assertIn("staff_member", ctx.exception.error_dict)

    def test_blocked_time_location_tenant_validation(self):
        start = timezone.now()
        blocked = BlockedTime(
            tenant=self.tenant,
            location=self.other_location,
            start_at=start,
            end_at=start + timedelta(hours=1),
            created_by=self.user,
        )

        with self.assertRaises(ValidationError) as ctx:
            blocked.full_clean()

        self.assertIn("location", ctx.exception.error_dict)

    def test_blocked_time_protects_created_by(self):
        start = timezone.now()
        BlockedTime.objects.create(
            tenant=self.tenant,
            location=self.location,
            start_at=start,
            end_at=start + timedelta(hours=1),
            created_by=self.user,
        )

        with self.assertRaises(ProtectedError):
            self.user.delete()

    def test_location_closure_create_and_str(self):
        start = timezone.now()
        closure = LocationClosure.objects.create(
            tenant=self.tenant,
            location=self.location,
            start_at=start,
            end_at=start + timedelta(days=1),
            reason="Holiday",
        )

        self.assertEqual(closure.location, self.location)
        self.assertIn("Main Location", str(closure))

    def test_location_closure_requires_valid_range(self):
        start = timezone.now()
        closure = LocationClosure(
            tenant=self.tenant,
            location=self.location,
            start_at=start,
            end_at=start,
        )

        with self.assertRaises(ValidationError) as ctx:
            closure.full_clean()

        self.assertIn("end_at", ctx.exception.error_dict)

    def test_location_closure_location_tenant_validation(self):
        start = timezone.now()
        closure = LocationClosure(
            tenant=self.tenant,
            location=self.other_location,
            start_at=start,
            end_at=start + timedelta(hours=1),
        )

        with self.assertRaises(ValidationError) as ctx:
            closure.full_clean()

        self.assertIn("location", ctx.exception.error_dict)

    def test_admin_module_imports(self):
        from apps.availability.admin import (
            BlockedTimeAdmin,
            LocationClosureAdmin,
            ScheduleBreakAdmin,
            StaffScheduleAdmin,
        )

        self.assertTrue(StaffScheduleAdmin is not None)
        self.assertTrue(ScheduleBreakAdmin is not None)
        self.assertTrue(BlockedTimeAdmin is not None)
        self.assertTrue(LocationClosureAdmin is not None)
