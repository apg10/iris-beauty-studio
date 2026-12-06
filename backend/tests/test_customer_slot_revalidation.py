"""Focused tests for is_customer_slot_bookable server-side revalidation."""

from datetime import UTC, datetime, timedelta
from datetime import time as dt_time

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.availability.models import BlockedTime, StaffSchedule
from apps.services.customer_availability import is_customer_slot_bookable
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant

User = get_user_model()


class _Fixtures:
    """Shared fixture builder for slot bookability tests."""

    @staticmethod
    def build(weekday=0):
        """Build tenant/location/service/staff/schedule/fixtures.

        Args:
            weekday: 0-based Python weekday (Mon=0 ... Sun=6). Default Monday.

        Returns:
            (tenant, location, service, staff, slot_start) tuple where
            slot_start is a valid future customer slot on the given weekday.
        """
        tenant = Tenant.objects.create(name="Slot Shop", slug="slot-shop")
        location = Location.objects.create(tenant=tenant, name="Main")

        # Schedule: Mon-Fri 09:00-17:00 for staff
        category = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
        service = Service.objects.create(
            tenant=tenant,
            category=category,
            name="Classic Cut",
            price=30.00,
            duration_minutes=60,
            buffer_before_minutes=0,
            buffer_after_minutes=0,
            is_active=True,
        )

        staff = StaffMember.objects.create(
            tenant=tenant,
            display_name="Alex",
            is_active=True,
            is_bookable=True,
        )

        # Link staff to location
        StaffLocation.objects.create(staff_member=staff, location=location)

        # Link staff to service
        ServiceStaff.objects.create(service=service, staff_member=staff, is_active=True)

        # Create a valid future date on the requested weekday
        today = datetime.now(tz=UTC).date()
        days_ahead = (weekday - today.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7  # ensure it's in the future
        slot_date = today + timedelta(days=days_ahead)

        # Create staff schedule for that weekday: 09:00-17:00
        StaffSchedule.objects.create(
            tenant=tenant,
            location=location,
            staff_member=staff,
            weekday=slot_date.weekday(),
            start_time=dt_time(9, 0),
            end_time=dt_time(17, 0),
            is_active=True,
        )

        # The first valid slot for a 60-min service with no buffers starts at 09:00
        # because the occupied window must fit within 09:00-17:00.
        # With buffer_before=0, service_start = occupied_start + 0 = 09:00
        slot_start = datetime(
            slot_date.year,
            slot_date.month,
            slot_date.day,
            9,
            0,
            tzinfo=UTC,
        )

        return tenant, location, service, staff, slot_start


class FutureScheduledSlotTest(TestCase):
    """Test 1: A future generated scheduled slot returns True."""

    def test_future_scheduled_slot_returns_true(self):
        """A slot that falls within an active schedule, is in the future,
        and exactly matches a calculated bookable slot should return True."""
        tenant, location, service, staff, slot_start = _Fixtures.build(weekday=0)

        result = is_customer_slot_bookable(
            tenant=tenant,
            location=location,
            service=service,
            staff_member=staff,
            start_at=slot_start,
            now=datetime.now(tz=UTC),
        )

        self.assertTrue(result)


class OutsideScheduleAndBlockedTimeTest(TestCase):
    """Test 2: Subtests proving outside-schedule and blocked-time slots return False."""

    def test_slot_revalidation(self):
        tenant, location, service, staff, slot_start = _Fixtures.build(weekday=0)

        # --- 2a. Outside-schedule: slot before schedule start ---
        with self.subTest("outside_schedule_before"):
            early_slot = slot_start - timedelta(hours=2)
            result = is_customer_slot_bookable(
                tenant=tenant,
                location=location,
                service=service,
                staff_member=staff,
                start_at=early_slot,
                now=datetime.now(tz=UTC),
            )
            self.assertFalse(result)

        # --- 2b. Outside-schedule: slot after schedule end ---
        with self.subTest("outside_schedule_after"):
            late_slot = slot_start + timedelta(hours=9)
            result = is_customer_slot_bookable(
                tenant=tenant,
                location=location,
                service=service,
                staff_member=staff,
                start_at=late_slot,
                now=datetime.now(tz=UTC),
            )
            self.assertFalse(result)

        # --- 2c. Blocked time covering the slot ---
        with self.subTest("blocked_time"):
            # Create a real user for the blocked time's created_by FK
            creator = User.objects.create_user(
                email="creator@test.local", password="secret"
            )
            # Create a blocked time that covers our slot_start
            BlockedTime.objects.create(
                tenant=tenant,
                staff_member=staff,
                location=location,
                start_at=slot_start - timedelta(minutes=30),
                end_at=slot_start + timedelta(minutes=90),
                reason="Testing",
                created_by=creator,
            )

            result = is_customer_slot_bookable(
                tenant=tenant,
                location=location,
                service=service,
                staff_member=staff,
                start_at=slot_start,
                now=datetime.now(tz=UTC),
            )
            self.assertFalse(result)
