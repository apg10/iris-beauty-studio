"""HTTP tests for the minimal tenant-scoped booking operator API."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.availability.models import (
    BlockedTime,
    LocationClosure,
    ScheduleBreak,
    StaffSchedule,
)
from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingPolicy,
    BookingService,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


def aware(hour, minute=0):
    return datetime(2026, 8, 17, hour, minute, tzinfo=UTC).isoformat()


class BookingAPITestCase(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="API Shop", slug="api-shop", legal_name="API Shop LLC")
        self.other_tenant = Tenant.objects.create(name="Other API", slug="other-api", legal_name="Other API LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.other_location = Location.objects.create(tenant=self.other_tenant, name="Other")
        User = get_user_model()
        self.owner = User.objects.create_user(email="owner@api.test", password="secret")
        self.manager = User.objects.create_user(email="manager@api.test", password="secret")
        self.barber = User.objects.create_user(email="barber@api.test", password="secret")
        self.invited = User.objects.create_user(email="invited@api.test", password="secret")
        for user, role, membership_status in (
            (self.owner, RoleChoices.OWNER, TenantMemberStatus.ACTIVE),
            (self.manager, RoleChoices.MANAGER, TenantMemberStatus.ACTIVE),
            (self.barber, RoleChoices.BARBER, TenantMemberStatus.ACTIVE),
            (self.invited, RoleChoices.MANAGER, TenantMemberStatus.INVITED),
        ):
            TenantMembership.objects.create(
                tenant=self.tenant,
                user=user,
                role=role,
                status=membership_status,
            )
        self.staff = StaffMember.objects.create(
            tenant=self.tenant,
            user=self.barber,
            display_name="API Barber",
            is_bookable=True,
        )
        self.other_same_tenant_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Other Tenant Barber",
            is_bookable=True,
        )
        self.other_staff = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
            is_bookable=True,
        )
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="Customer")
        self.other_customer = Customer.objects.create(tenant=self.other_tenant, first_name="Other")
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        other_category = ServiceCategory.objects.create(tenant=self.other_tenant, name="Other")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Classic Cut",
            price=Decimal("30.00"),
            duration_minutes=60,
        )
        self.other_service = Service.objects.create(
            tenant=self.other_tenant,
            category=other_category,
            name="Other Cut",
            price=Decimal("20.00"),
            duration_minutes=30,
        )
        ServiceStaff.objects.create(service=self.service, staff_member=self.staff)
        self.schedule = StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff,
            location=self.location,
            weekday=0,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        self.policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="No Deposit",
            is_default=True,
        )
        self.client = APIClient()

    def authenticate(self, user=None, tenant=None):
        self.client.force_login(user or self.owner)
        self.client.credentials(HTTP_X_TENANT_ID=str((tenant or self.tenant).pk))

    def hold_payload(self, **overrides):
        payload = {
            "location_id": self.location.pk,
            "customer_id": self.customer.pk,
            "staff_member_id": self.staff.pk,
            "service_id": self.service.pk,
            "start_at": aware(10),
        }
        payload.update(overrides)
        return payload

    def booking_payload(self, **overrides):
        payload = {
            "location_id": self.location.pk,
            "customer_id": self.customer.pk,
            "staff_member_id": self.staff.pk,
            "service_id": self.service.pk,
            "start_at": aware(10),
            "end_at": aware(11),
        }
        payload.update(overrides)
        return payload

    def test_anonymous_denied(self):
        response = self.client.get("/api/admin/booking-holds/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_active_operator_can_create_and_list_hold(self):
        self.authenticate(self.manager)

        created = self.client.post("/api/admin/booking-holds/", self.hold_payload(), format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["status"], BookingHold.Status.ACTIVE)
        self.assertEqual(created.data["tenant_id"], self.tenant.pk)
        self.assertIsNone(created.data["payment_id"])

        listed = self.client.get("/api/admin/booking-holds/")
        self.assertEqual(listed.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listed.data), 1)

    def test_hold_create_ignores_payload_payment_id(self):
        payment = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=123,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.CASH,
            amount=Decimal("10.00"),
            currency="USD",
        )
        self.authenticate(self.manager)

        created = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(payment_id=payment.pk),
            format="json",
        )

        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        hold = BookingHold.objects.get(pk=created.data["id"])
        self.assertIsNone(hold.payment_id)
        self.assertIsNone(created.data["payment_id"])

    def test_hold_read_returns_payment_id_when_present(self):
        payment = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=123,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.CASH,
            amount=Decimal("10.00"),
            currency="USD",
        )
        hold = BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 12, 0, tzinfo=UTC),
            payment=payment,
        )
        self.authenticate(self.manager)

        response = self.client.get("/api/admin/booking-holds/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["id"], hold.pk)
        self.assertEqual(response.data[0]["payment_id"], payment.pk)

    def test_hold_duration_buffers_and_expiry_are_backend_computed(self):
        self.service.buffer_before_minutes = 10
        self.service.buffer_after_minutes = 10
        self.service.save(update_fields=["buffer_before_minutes", "buffer_after_minutes"])
        self.authenticate(self.owner)

        created = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(end_at=aware(20), expires_at=aware(23, 59)),
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        hold = BookingHold.objects.get(pk=created.data["id"])
        self.assertEqual(hold.start_at, datetime(2026, 8, 17, 9, 50, tzinfo=UTC))
        self.assertEqual(hold.end_at, datetime(2026, 8, 17, 11, 10, tzinfo=UTC))
        self.assertGreater(hold.expires_at, timezone.now())
        self.assertLess(hold.expires_at, timezone.now() + timedelta(days=1, minutes=1))

    def test_hold_cross_tenant_ids_are_rejected_without_leak(self):
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(location_id=self.other_location.pk, customer_id=self.other_customer.pk),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(BookingHold.objects.count(), 0)

    def test_hold_rejects_staff_service_ineligibility_and_conflict(self):
        self.authenticate(self.owner)

        ineligible = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(staff_member_id=self.other_staff.pk),
            format="json",
        )
        self.assertEqual(ineligible.status_code, status.HTTP_400_BAD_REQUEST)

        unassigned_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Unassigned Barber",
            is_bookable=True,
        )
        ServiceStaff.objects.create(service=self.service, staff_member=unassigned_staff)
        unassigned = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(staff_member_id=unassigned_staff.pk),
            format="json",
        )
        self.assertEqual(unassigned.status_code, status.HTTP_400_BAD_REQUEST)

        first = self.client.post("/api/admin/booking-holds/", self.hold_payload(), format="json")
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        conflict = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(start_at=aware(10, 30)),
            format="json",
        )
        self.assertEqual(conflict.status_code, status.HTTP_409_CONFLICT)

    def test_hold_revalidates_backend_schedule(self):
        self.schedule.delete()
        self.authenticate(self.owner)

        response = self.client.post("/api/admin/booking-holds/", self.hold_payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(BookingHold.objects.count(), 0)

    def test_hold_accepts_second_same_day_schedule_window(self):
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff,
            location=self.location,
            weekday=0,
            start_time=time(18, 0),
            end_time=time(21, 0),
        )
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(start_at=aware(18)),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_hold_uses_location_timezone_for_local_weekday(self):
        self.location.timezone = "America/New_York"
        self.location.save(update_fields=["timezone"])
        self.schedule.delete()
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff,
            location=self.location,
            weekday=6,
            start_time=time(19, 0),
            end_time=time(22, 0),
        )
        self.authenticate(self.owner)
        start_at = datetime(2026, 8, 17, 0, 0, tzinfo=UTC).isoformat()

        response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(start_at=start_at),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_hold_rejects_break_blocked_time_and_location_closure(self):
        self.authenticate(self.owner)
        ScheduleBreak.objects.create(
            schedule=self.schedule,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        break_response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(),
            format="json",
        )
        self.assertEqual(break_response.status_code, status.HTTP_409_CONFLICT)

        self.schedule.breaks.all().delete()
        BlockedTime.objects.create(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            created_by=self.owner,
        )
        blocked_response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(),
            format="json",
        )
        self.assertEqual(blocked_response.status_code, status.HTTP_409_CONFLICT)

        BlockedTime.objects.all().delete()
        LocationClosure.objects.create(
            tenant=self.tenant,
            location=self.location,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
        )
        closure_response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(),
            format="json",
        )
        self.assertEqual(closure_response.status_code, status.HTTP_409_CONFLICT)

    def test_barber_can_only_create_for_own_staff_profile(self):
        self.authenticate(self.barber)
        response = self.client.post(
            "/api/admin/booking-holds/",
            self.hold_payload(staff_member_id=self.other_staff.pk),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_release_hold_returns_updated_state(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/booking-holds/", self.hold_payload(), format="json")

        response = self.client.post(f"/api/admin/booking-holds/{created.data['id']}/release/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], BookingHold.Status.RELEASED)

    def test_invited_membership_is_denied(self):
        self.authenticate(self.invited)
        response = self.client.get("/api/admin/booking-holds/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_barber_reads_only_own_staff_holds_and_bookings(self):
        own_hold = BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 9, 30, tzinfo=UTC),
        )
        other_hold = BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 12, 0, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 9, 30, tzinfo=UTC),
        )
        own_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        other_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 12, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.barber)

        holds = self.client.get("/api/admin/booking-holds/")
        bookings = self.client.get("/api/admin/bookings/")
        self.assertEqual([item["id"] for item in holds.data], [own_hold.pk])
        self.assertEqual([item["id"] for item in bookings.data], [own_booking.pk])
        self.assertEqual(
            self.client.get(f"/api/admin/booking-holds/{other_hold.pk}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get(f"/api/admin/bookings/{other_booking.pk}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_no_deposit_booking_creates_snapshots_history_and_confirmed_hold(self):
        self.policy.late_cancel_action = BookingPolicy.Action.CHARGE_FEE
        self.policy.late_cancel_fee_type = BookingPolicy.FeeType.FIXED
        self.policy.late_cancel_fee_value = Decimal("5.00")
        self.policy.no_show_action = BookingPolicy.Action.KEEP_DEPOSIT
        self.policy.no_show_fee_type = None
        self.policy.no_show_fee_value = None
        self.policy.save()
        self.authenticate(self.owner)

        response = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        booking = Booking.objects.get(pk=response.data["id"])
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(BookingService.objects.filter(booking=booking).count(), 1)
        self.assertEqual(BookingStatusHistory.objects.filter(booking=booking).count(), 1)
        hold = BookingHold.objects.get(booking=booking)
        self.assertEqual(hold.status, BookingHold.Status.CONFIRMED)
        self.assertGreater(hold.expires_at, timezone.now() + timedelta(minutes=1439))
        self.assertEqual(booking.booking_policy_snapshot["late_cancel_fee_value"], "5.00")
        self.assertEqual(booking.booking_policy_snapshot["no_show_action"], BookingPolicy.Action.KEEP_DEPOSIT)

    def test_payment_required_booking_is_rejected_without_side_effects(self):
        BookingPolicy.objects.filter(pk=self.policy.pk).update(
            deposit_type=BookingPolicy.DepositType.PERCENTAGE,
            deposit_value=Decimal("50.00"),
        )
        self.authenticate(self.owner)

        response = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingHold.objects.count(), 0)

    def test_booking_rejects_client_interval_that_does_not_match_service_duration(self):
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/bookings/",
            self.booking_payload(end_at=aware(10, 30)),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingHold.objects.count(), 0)

    def test_booking_rejects_staff_not_assigned_to_location(self):
        unassigned_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Unassigned Booking Barber",
            is_bookable=True,
        )
        ServiceStaff.objects.create(service=self.service, staff_member=unassigned_staff)
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/bookings/",
            self.booking_payload(staff_member_id=unassigned_staff.pk),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingHold.objects.count(), 0)

    def test_booking_preserves_visible_interval_and_uses_buffers_only_for_hold(self):
        self.service.buffer_before_minutes = 10
        self.service.buffer_after_minutes = 10
        self.service.save(update_fields=["buffer_before_minutes", "buffer_after_minutes"])
        self.authenticate(self.owner)

        response = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        booking = Booking.objects.get(pk=response.data["id"])
        hold = BookingHold.objects.get(booking=booking)
        line = BookingService.objects.get(booking=booking)
        self.assertEqual(booking.start_at, datetime(2026, 8, 17, 10, 0, tzinfo=UTC))
        self.assertEqual(booking.end_at, datetime(2026, 8, 17, 11, 0, tzinfo=UTC))
        self.assertEqual(booking.total_duration_minutes, 60)
        self.assertEqual(line.buffer_before_minutes_snapshot, 10)
        self.assertEqual(hold.start_at, datetime(2026, 8, 17, 9, 50, tzinfo=UTC))
        self.assertEqual(hold.end_at, datetime(2026, 8, 17, 11, 10, tzinfo=UTC))

    def test_confirmed_booking_buffer_blocks_adjacent_visible_booking(self):
        self.service.buffer_before_minutes = 10
        self.service.buffer_after_minutes = 10
        self.service.save(update_fields=["buffer_before_minutes", "buffer_after_minutes"])
        self.authenticate(self.owner)
        first = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)

        adjacent = self.client.post(
            "/api/admin/bookings/",
            self.booking_payload(start_at=aware(11), end_at=aware(12)),
            format="json",
        )

        self.assertEqual(adjacent.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(BookingHold.objects.count(), 1)

    def test_booking_cross_tenant_service_is_rejected(self):
        self.authenticate(self.owner)
        response = self.client.post(
            "/api/admin/bookings/",
            self.booking_payload(service_id=self.other_service.pk),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_booking_lifecycle_actions_follow_valid_state_order(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        booking_id = created.data["id"]

        checked_in = self.client.post(f"/api/admin/bookings/{booking_id}/check-in/", {"reason": "arrived"}, format="json")
        self.assertEqual(checked_in.status_code, status.HTTP_200_OK)
        self.assertEqual(checked_in.data["status"], Booking.Status.CHECKED_IN)

        started = self.client.post(f"/api/admin/bookings/{booking_id}/start-service/", format="json")
        self.assertEqual(started.status_code, status.HTTP_200_OK)
        self.assertEqual(started.data["status"], Booking.Status.IN_SERVICE)

        completed = self.client.post(f"/api/admin/bookings/{booking_id}/complete/", format="json")
        self.assertEqual(completed.status_code, status.HTTP_200_OK)
        self.assertEqual(completed.data["status"], Booking.Status.COMPLETED)

        booking = Booking.objects.get(pk=booking_id)
        self.assertEqual(booking.status, Booking.Status.COMPLETED)
        self.assertEqual(BookingStatusHistory.objects.filter(booking=booking).count(), 4)
        transitions = list(BookingStatusHistory.objects.filter(booking=booking).values_list("to_status", flat=True))
        self.assertEqual(
            transitions,
            [
                Booking.Status.CONFIRMED,
                Booking.Status.CHECKED_IN,
                Booking.Status.IN_SERVICE,
                Booking.Status.COMPLETED,
            ],
        )

    def test_booking_lifecycle_rejects_invalid_transition_without_history(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking = Booking.objects.get(pk=created.data["id"])
        initial_history_count = BookingStatusHistory.objects.filter(booking=booking).count()

        response = self.client.post(f"/api/admin/bookings/{booking.pk}/complete/", format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(BookingStatusHistory.objects.filter(booking=booking).count(), initial_history_count)

    def test_booking_cancel_sets_reason_and_blocks_later_actions(self):
        self.authenticate(self.manager)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking = Booking.objects.get(pk=created.data["id"])

        cancelled = self.client.post(
            f"/api/admin/bookings/{booking.pk}/cancel/",
            {"reason": "customer requested"},
            format="json",
        )
        self.assertEqual(cancelled.status_code, status.HTTP_200_OK)
        self.assertEqual(cancelled.data["status"], Booking.Status.CANCELLED)
        booking.refresh_from_db()
        self.assertEqual(booking.cancellation_reason, "customer requested")

        checked_in = self.client.post(f"/api/admin/bookings/{booking.pk}/check-in/", format="json")
        self.assertEqual(checked_in.status_code, status.HTTP_409_CONFLICT)

    def test_booking_mark_no_show_requires_start_time(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        future_booking = Booking.objects.get(pk=created.data["id"])
        future_booking.start_at = timezone.now() + timedelta(hours=1)
        future_booking.end_at = future_booking.start_at + timedelta(hours=1)
        future_booking.save(update_fields=["start_at", "end_at"])

        too_early = self.client.post(f"/api/admin/bookings/{future_booking.pk}/mark-no-show/", format="json")
        self.assertEqual(too_early.status_code, status.HTTP_409_CONFLICT)

        past_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=timezone.now() - timedelta(hours=2),
            end_at=timezone.now() - timedelta(hours=1),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        marked = self.client.post(
            f"/api/admin/bookings/{past_booking.pk}/mark-no-show/",
            {"reason": "did not arrive"},
            format="json",
        )
        self.assertEqual(marked.status_code, status.HTTP_200_OK)
        past_booking.refresh_from_db()
        self.assertEqual(past_booking.status, Booking.Status.NO_SHOW)
        self.assertEqual(past_booking.no_show_reason, "did not arrive")

    def test_barber_lifecycle_actions_are_limited_to_own_staff_bookings(self):
        own_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        other_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 12, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.barber)

        own_response = self.client.post(f"/api/admin/bookings/{own_booking.pk}/check-in/", format="json")
        other_response = self.client.post(f"/api/admin/bookings/{other_booking.pk}/check-in/", format="json")

        self.assertEqual(own_response.status_code, status.HTTP_200_OK)
        self.assertEqual(other_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_booking_detail_includes_payment_summary_when_unpaid(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking_id = created.data["id"]

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["payment_status_summary"], "UNPAID")
        self.assertEqual(payment_summary["paid_amount"], "0.00")
        self.assertEqual(payment_summary["remaining_amount"], "30.00")
        self.assertEqual(payment_summary["currency"], "USD")

    def test_booking_detail_payment_summary_counts_succeeded_payments(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking_id = created.data["id"]
        booking = Booking.objects.get(pk=booking_id)
        booking.remaining_amount = Decimal("10.00")
        booking.save(update_fields=["remaining_amount"])

        Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.REMAINING_BALANCE,
            provider=Payment.Provider.CASH,
            amount=Decimal("20.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
        )

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "20.00")
        self.assertEqual(payment_summary["remaining_amount"], "10.00")
        self.assertEqual(payment_summary["payment_status_summary"], "PARTIALLY_PAID")

    def test_booking_detail_payment_summary_fully_paid(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking_id = created.data["id"]
        booking = Booking.objects.get(pk=booking_id)
        booking.remaining_amount = Decimal("0.00")
        booking.save(update_fields=["remaining_amount"])

        Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.FULL_PAYMENT,
            provider=Payment.Provider.MANUAL,
            amount=Decimal("30.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
        )

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "30.00")
        self.assertEqual(payment_summary["remaining_amount"], "0.00")
        self.assertEqual(payment_summary["payment_status_summary"], "PAID")

    def test_booking_payment_summary_includes_deposit_paid_snapshot(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking = Booking.objects.get(pk=created.data["id"])
        booking.deposit_required_amount = Decimal("10.00")
        booking.deposit_paid_amount = Decimal("10.00")
        booking.remaining_amount = Decimal("20.00")
        booking.save(update_fields=["deposit_required_amount", "deposit_paid_amount", "remaining_amount"])

        response = self.client.get(f"/api/admin/bookings/{booking.pk}/")
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "10.00")
        self.assertEqual(payment_summary["remaining_amount"], "20.00")
        self.assertEqual(payment_summary["payment_status_summary"], "PARTIALLY_PAID")

    def test_booking_payment_summary_ignores_non_succeeded_payments(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking_id = created.data["id"]
        booking = Booking.objects.get(pk=booking_id)

        Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.REMAINING_BALANCE,
            provider=Payment.Provider.CASH,
            amount=Decimal("30.00"),
            currency="USD",
            status=Payment.Status.FAILED,
        )

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "0.00")
        self.assertEqual(payment_summary["payment_status_summary"], "UNPAID")

        Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.REMAINING_BALANCE,
            provider=Payment.Provider.CASH,
            amount=Decimal("30.00"),
            currency="USD",
            status=Payment.Status.PENDING,
        )

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "0.00")
        self.assertEqual(payment_summary["payment_status_summary"], "UNPAID")

    def test_booking_payment_summary_ignores_cross_tenant_payments(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking_id = created.data["id"]
        booking = Booking.objects.get(pk=booking_id)

        Payment.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.REMAINING_BALANCE,
            provider=Payment.Provider.CASH,
            amount=Decimal("30.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
        )

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        payment_summary = response.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "0.00")
        self.assertEqual(payment_summary["payment_status_summary"], "UNPAID")

    def test_booking_detail_payment_summary_does_not_expose_provider_client_secret(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        booking_id = created.data["id"]
        booking = Booking.objects.get(pk=booking_id)

        Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.REMAINING_BALANCE,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("30.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
        )

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")
        payment_summary = response.data["payment_summary"]
        self.assertNotIn("provider_client_secret", payment_summary)

    def test_booking_list_with_date_filter(self):
        self.tenant.timezone = "Invalid/Zone"
        self.tenant.save(update_fields=["timezone"])
        self.authenticate(self.owner)
        booking_today = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 18, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 18, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )

        response = self.client.get("/api/admin/bookings/?date=2026-08-17")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], booking_today.pk)

    def test_booking_list_date_filter_excludes_cross_tenant_bookings(self):
        _cross_booking_on_same_date = Booking.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            customer=self.other_customer,
            staff_member=self.other_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("20.00"),
            remaining_amount=Decimal("20.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        own_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?date=2026-08-17")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], own_booking.pk)

    def test_booking_list_invalid_date_returns_400(self):
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?date=not-a-date")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_booking_list_with_staff_id_filter(self):
        self.authenticate(self.owner)
        booking_staff1 = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )

        response = self.client.get(f"/api/admin/bookings/?staff_id={self.staff.pk}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], booking_staff1.pk)

    def test_booking_list_date_and_staff_id_filter_compose(self):
        self.authenticate(self.owner)
        booking_same_day_same_staff = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 18, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 18, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )

        response = self.client.get(f"/api/admin/bookings/?date=2026-08-17&staff_id={self.staff.pk}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], booking_same_day_same_staff.pk)

    def test_barber_passing_another_staffs_id_still_sees_only_own_bookings(self):
        own_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.barber)

        response = self.client.get(
            f"/api/admin/bookings/?date=2026-08-17&staff_id={self.other_same_tenant_staff.pk}"
        )

        # Barber can only see their own staff bookings; passing another staff's ID
        # combined with BARBER restraint yields no results.
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)

        # Barber still sees their own booking without a misleading staff_id filter.
        response2 = self.client.get(f"/api/admin/bookings/?date=2026-08-17&staff_id={self.staff.pk}")
        self.assertEqual(len(response2.data), 1)
        self.assertEqual(response2.data[0]["id"], own_booking.pk)

    def test_booking_list_filters_by_status(self):
        booking_confirmed = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.COMPLETED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?status=CONFIRMED")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], booking_confirmed.pk)

    def test_booking_list_invalid_status_returns_400(self):
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?status=INVALID_STATUS")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_booking_list_date_staff_id_and_status_compose(self):
        matching_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.COMPLETED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 16, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 18, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 18, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get(f"/api/admin/bookings/?date=2026-08-17&staff_id={self.staff.pk}&status=CONFIRMED")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], matching_booking.pk)

    def test_booking_list_filters_by_location_id(self):
        second_location = Location.objects.create(tenant=self.tenant, name="Second")
        booking_location1 = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=second_location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get(f"/api/admin/bookings/?location_id={self.location.pk}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], booking_location1.pk)

    def test_booking_list_invalid_location_id_returns_400(self):
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?location_id=abc")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_booking_list_date_staff_id_status_and_location_id_compose(self):
        self.tenant.timezone = "Invalid/Zone"
        self.tenant.save(update_fields=["timezone"])
        second_location = Location.objects.create(tenant=self.tenant, name="Second")
        matching_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.COMPLETED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=second_location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get(
            f"/api/admin/bookings/?date=2026-08-17&staff_id={self.staff.pk}&status=CONFIRMED&location_id={self.location.pk}&customer_id={self.customer.pk}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], matching_booking.pk)

    def test_booking_list_filters_by_customer_id(self):
        second_customer = Customer.objects.create(tenant=self.tenant, first_name="Second")
        booking_customer1 = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=second_customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get(f"/api/admin/bookings/?customer_id={self.customer.pk}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], booking_customer1.pk)

    def test_booking_list_invalid_customer_id_returns_400(self):
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?customer_id=abc")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_booking_list_composes_all_filters_with_customer_id(self):
        second_location = Location.objects.create(tenant=self.tenant, name="Second")
        second_customer = Customer.objects.create(tenant=self.tenant, first_name="Second")
        matching_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.COMPLETED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=second_location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=second_customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.other_same_tenant_staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get(
            f"/api/admin/bookings/?date=2026-08-17&staff_id={self.staff.pk}&status=CONFIRMED&location_id={self.location.pk}&customer_id={self.customer.pk}"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], matching_booking.pk)

    def test_admin_booking_list_returns_ascending_start_at_even_when_created_out_of_order(self):
        late_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 14, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 15, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        early_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        middle_booking = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 12, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 13, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        self.authenticate(self.owner)

        response = self.client.get("/api/admin/bookings/?date=2026-08-17")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["id"] for item in response.data],
            [early_booking.pk, middle_booking.pk, late_booking.pk],
        )

    def test_admin_booking_list_orders_by_ascending_id_for_same_start_at(self):
        self.authenticate(self.owner)

        booking_a = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 5, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 6, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )
        booking_b = Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 17, 5, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 6, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            remaining_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )

        response = self.client.get("/api/admin/bookings/?date=2026-08-17")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [booking_a.pk, booking_b.pk])

    def test_owner_list_response_includes_joined_customer_display_name(self):
        self.customer.first_name = "John"
        self.customer.last_name = "Doe"
        self.customer.save(update_fields=["first_name", "last_name"])

        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        booking_id = created.data["id"]

        response = self.client.get("/api/admin/bookings/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        listing_item = next(item for item in response.data if item["id"] == booking_id)
        self.assertEqual(listing_item["customer_display_name"], "John Doe")

    def test_owner_detail_response_includes_customer_display_name(self):
        self.customer.first_name = "Jane"
        self.customer.last_name = "Smith"
        self.customer.save(update_fields=["first_name", "last_name"])

        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        booking_id = created.data["id"]

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["customer_display_name"], "Jane Smith")

    def test_nameless_customer_returns_fallback_and_does_not_expose_pii(self):
        nameless_customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="",
            last_name="",
            email="nameless@example.com",
            phone="555-0000",
        )
        self.authenticate(self.owner)
        created = self.client.post(
            "/api/admin/bookings/",
            self.booking_payload(customer_id=nameless_customer.pk),
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        booking_id = created.data["id"]

        response_detail = self.client.get(f"/api/admin/bookings/{booking_id}/")
        response_list = self.client.get("/api/admin/bookings/")
        expected = f"Customer #{nameless_customer.pk}"

        self.assertEqual(response_detail.status_code, status.HTTP_200_OK)
        self.assertEqual(response_list.status_code, status.HTTP_200_OK)
        self.assertEqual(response_detail.data["customer_display_name"], expected)
        listing_item = next(
            item for item in response_list.data if item["id"] == booking_id
        )
        self.assertEqual(listing_item["customer_display_name"], expected)

    def test_owner_list_response_includes_staff_display_name(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        booking_id = created.data["id"]

        response = self.client.get("/api/admin/bookings/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        listing_item = next(item for item in response.data if item["id"] == booking_id)
        self.assertEqual(listing_item["staff_display_name"], "API Barber")

    def test_owner_detail_response_includes_staff_display_name(self):
        self.authenticate(self.owner)
        created = self.client.post("/api/admin/bookings/", self.booking_payload(), format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        booking_id = created.data["id"]

        response = self.client.get(f"/api/admin/bookings/{booking_id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["staff_display_name"], "API Barber")

    def test_empty_whitespace_display_name_returns_staff_fallback(self):
        self.owner.first_name = "Private"
        self.owner.last_name = "Operator"
        self.owner.save(update_fields=["first_name", "last_name"])
        blank_staff = StaffMember.objects.create(
            tenant=self.tenant,
            user=self.owner,
            display_name="   ",
            is_bookable=True,
        )
        StaffLocation.objects.create(staff_member=blank_staff, location=self.location)
        ServiceStaff.objects.create(service=self.service, staff_member=blank_staff)
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=blank_staff,
            location=self.location,
            weekday=0,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/bookings/",
            self.booking_payload(staff_member_id=blank_staff.pk),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        booking_id = response.data["id"]

        expected = f"Staff #{blank_staff.pk}"

        for display_name in ("", "   "):
            with self.subTest(display_name=display_name):
                blank_staff.display_name = display_name
                blank_staff.save(update_fields=["display_name"])
                detail = self.client.get(f"/api/admin/bookings/{booking_id}/")
                list_resp = self.client.get("/api/admin/bookings/")

                self.assertEqual(detail.status_code, status.HTTP_200_OK)
                self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
                self.assertEqual(detail.data["staff_member_id"], blank_staff.pk)
                self.assertEqual(detail.data["staff_display_name"], expected)
                listing_item = next(item for item in list_resp.data if item["id"] == booking_id)
                self.assertEqual(listing_item["staff_member_id"], blank_staff.pk)
                self.assertEqual(listing_item["staff_display_name"], expected)
