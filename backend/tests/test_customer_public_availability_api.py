"""HTTP contract tests for the public Customer availability endpoint."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.availability.models import BlockedTime, LocationClosure, StaffSchedule
from apps.bookings.models import Booking, BookingHold, BookingService
from apps.customers.models import Customer
from apps.services.models import Service, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant, TenantStatus

NEW_YORK = ZoneInfo("America/New_York")


class PublicCustomerAvailabilityAPITestCase(APITestCase):
    target_date = date(2030, 1, 7)  # Monday, safely after the test runtime date.

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop",
            slug="main-shop",
            legal_name="Main Shop Pty Ltd",
            timezone="America/New_York",
            currency="USD",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="other-shop",
            legal_name="Other Shop Pty Ltd",
        )
        self.location = Location.objects.create(
            tenant=self.tenant,
            name="Main Location",
            timezone="America/New_York",
        )
        self.other_location = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Location",
        )
        self.staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alex Barber",
            is_active=True,
            is_bookable=True,
        )
        StaffLocation.objects.create(
            staff_member=self.staff,
            location=self.location,
        )
        self.service = Service.objects.create(
            tenant=self.tenant,
            name="Classic Cut",
            price=Decimal("35.00"),
            duration_minutes=60,
            currency="USD",
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=self.staff,
        )
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff,
            location=self.location,
            weekday=self.target_date.weekday(),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )

    def availability_url(self, slug="main-shop", **params):
        query = {
            "service_id": self.service.pk,
            "location_id": self.location.pk,
            "date": self.target_date.isoformat(),
            **params,
        }
        encoded = "&".join(f"{key}={value}" for key, value in query.items())
        return f"/api/customer/shops/{slug}/availability/?{encoded}"

    def test_anonymous_active_tenant_returns_calculated_customer_safe_slots(self):
        response = self.client.get(self.availability_url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["tenant"], {"slug": "main-shop", "name": "Main Shop"})
        self.assertEqual(
            response.data["location"],
            {"id": self.location.pk, "name": "Main Location", "timezone": "America/New_York"},
        )
        self.assertEqual(response.data["service"]["id"], self.service.pk)
        self.assertEqual(response.data["date"], "2030-01-07")
        self.assertEqual(
            response.data["slots"][0],
            {
                "start_at": "2030-01-07T14:00:00Z",
                "end_at": "2030-01-07T15:00:00Z",
                "staff_member_id": self.staff.pk,
            },
        )
        self.assertNotIn("legal_name", response.data["tenant"])
        self.assertNotIn("email", response.data["location"])

    def test_unknown_or_inactive_tenant_is_not_publicly_visible(self):
        self.tenant.status = TenantStatus.SUSPENDED
        self.tenant.save(update_fields=["status"])

        for slug in ("main-shop", "missing-shop"):
            with self.subTest(slug=slug):
                response = self.client.get(self.availability_url(slug=slug))
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cross_tenant_service_or_location_is_not_accepted(self):
        other_service = Service.objects.create(
            tenant=self.other_tenant,
            name="Other Cut",
            price=Decimal("40.00"),
            duration_minutes=30,
        )

        response = self.client.get(self.availability_url(service_id=other_service.pk))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        response = self.client.get(self.availability_url(location_id=self.other_location.pk))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_required_parameters_and_date_format_are_validated(self):
        base = self.availability_url()
        for parameter in ("service_id", "location_id", "date"):
            with self.subTest(parameter=parameter):
                query = {
                    "service_id": self.service.pk,
                    "location_id": self.location.pk,
                    "date": self.target_date.isoformat(),
                }
                del query[parameter]
                response = self.client.get(
                    "/api/customer/shops/main-shop/availability/", query
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        for invalid_date in ("2030-1-07", "20300107", "not-a-date"):
            with self.subTest(invalid_date=invalid_date):
                response = self.client.get(base.replace("2030-01-07", invalid_date))
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_ineligible_staff_and_inactive_links_produce_empty_slots(self):
        for change in (
            ("staff", "is_bookable", False),
            ("service_staff", "is_active", False),
        ):
            with self.subTest(change=change):
                if change[0] == "staff":
                    self.staff.is_bookable = change[2]
                    self.staff.save(update_fields=[change[1]])
                else:
                    link = self.service.assigned_staff.get(staff_member=self.staff)
                    link.is_active = change[2]
                    link.save(update_fields=[change[1]])

                response = self.client.get(self.availability_url())

                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.data["slots"], [])

                if change[0] == "staff":
                    self.staff.is_bookable = True
                    self.staff.save(update_fields=["is_bookable"])
                else:
                    link.is_active = True
                    link.save(update_fields=["is_active"])

    def test_break_closure_and_blocked_time_are_applied(self):
        user = get_user_model().objects.create_user(
            email="operator@example.com", password="password123"
        )
        from apps.availability.models import ScheduleBreak

        schedule = self.staff.schedules.get()
        ScheduleBreak.objects.create(
            schedule=schedule,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        day_start = datetime.combine(self.target_date, time.min, tzinfo=NEW_YORK)
        LocationClosure.objects.create(
            tenant=self.tenant,
            location=self.location,
            start_at=day_start + timedelta(hours=9),
            end_at=day_start + timedelta(hours=10),
        )
        BlockedTime.objects.create(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            start_at=day_start + timedelta(hours=11),
            end_at=day_start + timedelta(hours=12),
            created_by=user,
        )

        response = self.client.get(self.availability_url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["slots"], [])

    def test_existing_booking_buffers_and_active_holds_block_occupied_windows(self):
        self.service.duration_minutes = 30
        self.service.save(update_fields=["duration_minutes"])
        customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Taylor",
        )
        booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2030, 1, 7, 10, 0, tzinfo=NEW_YORK),
            end_at=datetime(2030, 1, 7, 10, 30, tzinfo=NEW_YORK),
            total_duration_minutes=30,
            subtotal_amount=Decimal("35.00"),
            remaining_amount=Decimal("35.00"),
            currency="USD",
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot=self.service.name,
            price_snapshot=self.service.price,
            duration_minutes_snapshot=30,
            buffer_before_minutes_snapshot=15,
            buffer_after_minutes_snapshot=15,
        )
        BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2030, 1, 7, 11, 0, tzinfo=NEW_YORK),
            end_at=datetime(2030, 1, 7, 11, 30, tzinfo=NEW_YORK),
            expires_at=timezone.now() + timedelta(hours=1),
            status=BookingHold.Status.ACTIVE,
        )

        response = self.client.get(self.availability_url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        slots = response.data["slots"]
        self.assertTrue(any(slot["start_at"].startswith("2030-01-07T14:00") for slot in slots))
        self.assertFalse(any(slot["start_at"].startswith("2030-01-07T14:30") for slot in slots))
        self.assertFalse(any(slot["start_at"].startswith("2030-01-07T15:45") for slot in slots))
        self.assertTrue(any(slot["start_at"].startswith("2030-01-07T16:30") for slot in slots))

    def test_expired_hold_and_nonblocking_booking_status_do_not_block(self):
        customer = Customer.objects.create(tenant=self.tenant, first_name="Jordan")
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            status=Booking.Status.NO_SHOW,
            start_at=datetime(2030, 1, 7, 9, 0, tzinfo=NEW_YORK),
            end_at=datetime(2030, 1, 7, 10, 0, tzinfo=NEW_YORK),
            total_duration_minutes=60,
            subtotal_amount=Decimal("35.00"),
            remaining_amount=Decimal("35.00"),
            currency="USD",
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2030, 1, 7, 9, 0, tzinfo=NEW_YORK),
            end_at=datetime(2030, 1, 7, 10, 0, tzinfo=NEW_YORK),
            expires_at=timezone.now() - timedelta(minutes=1),
            status=BookingHold.Status.ACTIVE,
        )

        response = self.client.get(self.availability_url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            any(
                slot["start_at"].startswith("2030-01-07T14:00")
                for slot in response.data["slots"]
            )
        )

    @override_settings(USE_TZ=True)
    def test_invalid_location_timezone_fails_closed(self):
        self.location.timezone = "Not/AZone"
        self.location.save(update_fields=["timezone"])

        response = self.client.get(self.availability_url())

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {"detail": "Availability is unavailable for this location."})

    def test_spring_forward_omits_nonexistent_local_slots(self):
        self.service.duration_minutes = 30
        self.service.save(update_fields=["duration_minutes"])
        spring_forward = date(2030, 3, 10)  # Sunday in America/New_York.
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff,
            location=self.location,
            weekday=spring_forward.weekday(),
            start_time=time(1, 0),
            end_time=time(4, 0),
        )

        response = self.client.get(
            self.availability_url(date=spring_forward.isoformat())
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["slots"])
        local_starts = [
            datetime.fromisoformat(slot["start_at"]).astimezone(NEW_YORK)
            for slot in response.data["slots"]
        ]
        self.assertTrue(all(start.hour != 2 for start in local_starts))

    def test_post_is_not_supported(self):
        response = self.client.post(self.availability_url(), {})

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    # ================================================================ staff_id filtering tests

    def _create_second_staff(self):
        """Helper to create a second eligible staff member with overlapping schedule."""
        second = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Blake Barber",
            is_active=True,
            is_bookable=True,
        )
        StaffLocation.objects.create(
            staff_member=second,
            location=self.location,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=second,
        )
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=second,
            location=self.location,
            weekday=self.target_date.weekday(),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )
        return second

    def test_staff_id_omitted_preserves_multi_staff_behavior(self):
        """Test 1: staff_id omitted preserves current multi-staff behavior."""
        second = self._create_second_staff()
        response = self.client.get(self.availability_url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_ids_in_slots = {slot["staff_member_id"] for slot in response.data["slots"]}
        # Both eligible staff must appear.
        self.assertIn(self.staff.pk, staff_ids_in_slots)
        self.assertIn(second.pk, staff_ids_in_slots)

    def test_valid_staff_id_returns_only_that_staff_slots(self):
        """Test 2: valid staff_id returns only that staff member's slots."""
        _second = self._create_second_staff()
        response = self.client.get(
            self.availability_url(staff_id=self.staff.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Non-empty proof: filtering must actually return slots, not vacuously pass.
        self.assertTrue(len(response.data["slots"]) > 0, "Slots must exist before verifying staff filtering.")
        for slot in response.data["slots"]:
            self.assertEqual(slot["staff_member_id"], self.staff.pk)

    def test_another_eligible_barber_slots_excluded(self):
        """Test 3: another eligible barber's slots are excluded when staff_id is provided."""
        second = self._create_second_staff()
        response = self.client.get(
            self.availability_url(staff_id=self.staff.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Non-empty proof: must have slots before verifying exclusion.
        self.assertTrue(len(response.data["slots"]) > 0, "Slots must exist before verifying exclusion.")
        staff_ids_in_slots = {slot["staff_member_id"] for slot in response.data["slots"]}
        self.assertNotIn(second.pk, staff_ids_in_slots)

    def test_every_returned_staff_member_id_equals_requested(self):
        """Test 4: every returned staff_member_id equals requested staff_id."""
        second = self._create_second_staff()
        response = self.client.get(
            self.availability_url(staff_id=second.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Non-empty proof: must have slots before verifying IDs.
        self.assertTrue(len(response.data["slots"]) > 0, "Slots must exist before verifying staff_member_id values.")
        for slot in response.data["slots"]:
            self.assertEqual(slot["staff_member_id"], second.pk)

    def test_malformed_staff_id_returns_400(self):
        """Test 5: malformed staff_id returns 400."""
        for bad_value in ("abc", "3.14", "", "99x"):
            with self.subTest(value=bad_value):
                response = self.client.get(
                    self.availability_url(staff_id=bad_value)
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unknown_staff_id_returns_404(self):
        """Test 6: unknown staff_id returns 404."""
        response = self.client.get(
            self.availability_url(staff_id=99999)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cross_tenant_staff_id_returns_404(self):
        """Test 7: cross-tenant staff_id returns 404."""
        other_staff = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
            is_active=True,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=other_staff,
        )
        StaffLocation.objects.create(
            staff_member=other_staff,
            location=self.location,
        )
        response = self.client.get(
            self.availability_url(staff_id=other_staff.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_inactive_staff_id_returns_404(self):
        """Test 8: inactive staff_id returns 404."""
        inactive = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Inactive Barber",
            is_active=False,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=inactive,
        )
        StaffLocation.objects.create(
            staff_member=inactive,
            location=self.location,
        )
        response = self.client.get(
            self.availability_url(staff_id=inactive.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_bookable_staff_id_returns_404(self):
        """Test 9: non-bookable staff_id returns 404."""
        non_bookable = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Non-bookable Barber",
            is_active=True,
            is_bookable=False,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=non_bookable,
        )
        StaffLocation.objects.create(
            staff_member=non_bookable,
            location=self.location,
        )
        response = self.client.get(
            self.availability_url(staff_id=non_bookable.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_staff_not_assigned_to_service_returns_404(self):
        """Test 10: staff not assigned to requested service returns 404."""
        unlinked = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Unlinked Barber",
            is_active=True,
            is_bookable=True,
        )
        StaffLocation.objects.create(
            staff_member=unlinked,
            location=self.location,
        )
        response = self.client.get(
            self.availability_url(staff_id=unlinked.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_staff_not_assigned_to_location_returns_404(self):
        """Test 11: staff not assigned to requested location returns 404."""
        no_loc = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="No Location Barber",
            is_active=True,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=no_loc,
        )
        response = self.client.get(
            self.availability_url(staff_id=no_loc.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_inactive_service_staff_link_returns_404(self):
        """Test 12: inactive ServiceStaff relationship returns 404."""
        inactive_link = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Inactive Link Barber",
            is_active=True,
            is_bookable=True,
        )
        ss_link = ServiceStaff.objects.create(
            service=self.service,
            staff_member=inactive_link,
            is_active=False,
        )
        StaffLocation.objects.create(
            staff_member=inactive_link,
            location=self.location,
        )
        response = self.client.get(
            self.availability_url(staff_id=inactive_link.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        ss_link.is_active = True
        ss_link.save(update_fields=["is_active"])

    def test_eligible_staff_with_no_schedule_returns_200_empty(self):
        """Test 13: valid eligible staff with no schedule/slots returns 200 with []."""
        no_sched = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="No Schedule Barber",
            is_active=True,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=no_sched,
        )
        StaffLocation.objects.create(
            staff_member=no_sched,
            location=self.location,
        )
        response = self.client.get(
            self.availability_url(staff_id=no_sched.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["slots"], [])

    def test_booking_hold_conflict_logic_applies_when_filtered(self):
        """Test 14: existing booking/hold conflict logic still applies when filtered by staff."""
        # Use a short service duration (15 min) so the 3-hour schedule produces
        # enough slots to block two while still having at least one remaining.
        original_duration = self.service.duration_minutes
        self.service.duration_minutes = 15
        self.service.save(update_fields=["duration_minutes"])

        customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Conflicted",
        )

        # A. Capture baseline slots for the selected staff BEFORE any blockers.
        baseline = self.client.get(
            self.availability_url(staff_id=self.staff.pk)
        )
        self.assertEqual(baseline.status_code, status.HTTP_200_OK)
        self.assertTrue(
            len(baseline.data["slots"]) > 0,
            "Baseline must produce slots to prove conflict logic.",
        )

        # Extract actual slot start times in local time for precise blocking.
        baseline_slot_starts = [
            datetime.fromisoformat(s["start_at"]).astimezone(NEW_YORK)
            for s in baseline.data["slots"]
        ]
        self.assertTrue(len(baseline_slot_starts) >= 3, "Need at least 3 baseline slots to test booking + hold.")

        # Pick the first slot as the booking target and the third as the hold target.
        target_booking_slot = baseline_slot_starts[0]
        target_hold_slot = baseline_slot_starts[2]

        # B. Create a CONFIRMED booking that blocks the first slot.
        booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=target_booking_slot,
            end_at=target_booking_slot + timedelta(minutes=self.service.duration_minutes),
            total_duration_minutes=self.service.duration_minutes,
            subtotal_amount=Decimal("35.00"),
            remaining_amount=Decimal("35.00"),
            currency="USD",
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot=self.service.name,
            price_snapshot=self.service.price,
            duration_minutes_snapshot=self.service.duration_minutes,
            buffer_before_minutes_snapshot=self.service.buffer_before_minutes,
            buffer_after_minutes_snapshot=self.service.buffer_after_minutes,
        )

        # C. Create an ACTIVE non-expired hold that blocks the third slot.
        BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            service=self.service,
            start_at=target_hold_slot,
            end_at=target_hold_slot + timedelta(minutes=self.service.duration_minutes),
            expires_at=timezone.now() + timedelta(hours=1),
            status=BookingHold.Status.ACTIVE,
        )

        # B/C. After blockers: both target slots must be absent for the SAME staff_id.
        filtered = self.client.get(
            self.availability_url(staff_id=self.staff.pk)
        )
        self.assertEqual(filtered.status_code, status.HTTP_200_OK)
        filtered_slot_starts = [
            datetime.fromisoformat(s["start_at"]).astimezone(NEW_YORK)
            for s in filtered.data["slots"]
        ]
        self.assertNotIn(
            target_booking_slot,
            filtered_slot_starts,
            "The booking-target slot must be absent after the blocking booking is created.",
        )
        self.assertNotIn(
            target_hold_slot,
            filtered_slot_starts,
            "The hold-target slot must be absent after the active hold is created.",
        )

        # D. At least one non-conflicting slot still exists.
        self.assertTrue(
            len(filtered.data["slots"]) > 0,
            "At least one non-conflicting slot must remain after blocking two specific slots.",
        )

        # Restore original service duration.
        self.service.duration_minutes = original_duration
        self.service.save(update_fields=["duration_minutes"])

    def test_timezone_dst_behavior_unchanged_when_filtered(self):
        """Test 15: existing timezone/DST behavior remains intact when filtered by staff."""
        spring_forward = date(2030, 3, 10)  # Sunday in America/New_York.
        second = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Spring Barber",
            is_active=True,
            is_bookable=True,
        )
        StaffLocation.objects.create(
            staff_member=second,
            location=self.location,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=second,
        )
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=second,
            location=self.location,
            weekday=spring_forward.weekday(),
            start_time=time(1, 0),
            end_time=time(4, 0),
        )
        response = self.client.get(
            self.availability_url(date=spring_forward.isoformat(), staff_id=second.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["slots"])
        local_starts = [
            datetime.fromisoformat(slot["start_at"]).astimezone(NEW_YORK)
            for slot in response.data["slots"]
        ]
        # No slot should fall in the nonexistent 2 AM hour.
        self.assertTrue(all(start.hour != 2 for start in local_starts))

    def test_post_with_staff_id_returns_405(self):
        """Test 16: POST remains 405 even with staff_id."""
        response = self.client.post(
            self.availability_url(staff_id=self.staff.pk), {}
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
