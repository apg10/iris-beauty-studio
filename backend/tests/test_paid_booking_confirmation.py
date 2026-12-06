"""Focused tests for confirm_paid_booking_hold domain service (TASK-020D1)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.bookings.domain import (
    BookingConflictError,
    BookingNotFoundError,
    BookingStateError,
    BookingValidationError,
    confirm_paid_booking_hold,
)
from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingService,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


def _now() -> datetime:
    return timezone.now()


def _make_setup():
    tenant = Tenant.objects.create(name="PayConfirm Shop", slug="pay-confirm-shop", legal_name="PC Shop LLC")
    other_tenant = Tenant.objects.create(name="Other Shop", slug="other-shop", legal_name="Other LLC")
    location = Location.objects.create(tenant=tenant, name="Main")
    other_location = Location.objects.create(tenant=other_tenant, name="Other")
    staff = StaffMember.objects.create(tenant=tenant, display_name="Cash", is_bookable=True)
    StaffLocation.objects.create(staff_member=staff, location=location)
    customer = Customer.objects.create(tenant=tenant, first_name="Payer")
    category = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
    service = Service.objects.create(
        tenant=tenant,
        category=category,
        name="Trim",
        price=Decimal("25.00"),
        duration_minutes=30,
    )
    return {
        "tenant": tenant,
        "other_tenant": other_tenant,
        "location": location,
        "other_location": other_location,
        "staff": staff,
        "customer": customer,
        "service": service,
        "now": _now(),
    }


class TestConfirmPaidBookingHold(TestCase):
    def _make_active_hold(self, setup, **overrides):
        values = {
            "tenant": setup["tenant"],
            "location": setup["location"],
            "staff_member": setup["staff"],
            "customer": setup["customer"],
            "service": setup["service"],
            "start_at": setup["now"] + timedelta(hours=2),
            "end_at": setup["now"] + timedelta(hours=3),
            "expires_at": setup["now"] + timedelta(minutes=10),
        }
        values.update(overrides)
        hold = BookingHold(**values)
        hold.full_clean()
        hold.save()
        return hold

    def _make_payment(self, setup, hold, *, status=Payment.Status.SUCCEEDED, tenant=None, context_type="BOOKING", context_id=None):
        p_tenant = tenant or setup["tenant"]
        payment = Payment.objects.create(
            tenant=p_tenant,
            customer=setup["customer"],
            context_type=context_type,
            context_id=context_id or hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            provider_payment_id=f"pi_{status.lower()}_{hold.pk}",
            amount=Decimal("10.00"),
            currency="USD",
            status=status,
        )
        hold.payment = payment
        hold.save(update_fields=["payment"])
        return payment

    # ---- test 1: SUCCEEDED linked payment confirms active hold ----
    def test_01_succeeded_payment_confirms_active_hold(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        booking = confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        self.assertIsInstance(booking, Booking)

    # ---- test 2: confirmation creates exactly one Booking ----
    def test_02_creates_exactly_one_booking(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        self.assertEqual(Booking.objects.filter(tenant=s["tenant"]).count(), 1)

    # ---- test 3: confirmation creates BookingService snapshot ----
    def test_03_creates_bookingservice_snapshot(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        booking = Booking.objects.get(tenant=s["tenant"])
        self.assertEqual(booking.services.count(), 1)
        bs = booking.services.first()
        self.assertEqual(bs.service_id, hold.service_id)
        self.assertEqual(bs.service_name_snapshot, s["service"].name)
        self.assertEqual(bs.price_snapshot, s["service"].price)
        self.assertEqual(bs.duration_minutes_snapshot, s["service"].duration_minutes)

    # ---- test 4: confirmation creates BookingStatusHistory ----
    def test_04_creates_bookingstatushistory(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        booking = Booking.objects.get(tenant=s["tenant"])
        self.assertEqual(booking.status_history.count(), 1)

    # ---- test 5: hold becomes CONFIRMED and has booking_id ----
    def test_05_holdbecomes_confirmed_and_has_booking_id(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        hold.refresh_from_db()
        self.assertEqual(hold.status, BookingHold.Status.CONFIRMED)
        self.assertIsNotNone(hold.booking_id)

    # ---- test 6: duplicate call returns existing booking and creates no duplicates ----
    def test_06_idempotent_returns_existing_and_creates_no_duplicates(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        first_booking = confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        second_booking = confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        booking_count = Booking.objects.filter(tenant=s["tenant"]).count()
        service_count = BookingService.objects.filter(booking__tenant=s["tenant"]).count()
        history_count = BookingStatusHistory.objects.filter(booking__tenant=s["tenant"]).count()
        self.assertEqual(first_booking.pk, second_booking.pk)
        self.assertEqual(booking_count, 1)
        self.assertEqual(service_count, 1)
        self.assertEqual(history_count, 1)

    # ---- test 7: PENDING payment does not confirm ----
    def test_07_pending_payment_does_not_confirm(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold, status=Payment.Status.PENDING)
        with self.assertRaises(BookingStateError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 8: PROCESSING payment does not confirm ----
    def test_08_processing_payment_does_not_confirm(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold, status=Payment.Status.PROCESSING)
        with self.assertRaises(BookingStateError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 9: FAILED payment does not confirm ----
    def test_09_failed_payment_does_not_confirm(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold, status=Payment.Status.FAILED)
        with self.assertRaises(BookingStateError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 10: expired hold does not confirm ----
    def test_10_expired_hold_does_not_confirm(self):
        s = _make_setup()
        past = s["now"] - timedelta(minutes=5)
        future_slot = s["now"] + timedelta(hours=2)
        hold = BookingHold.objects.create(
            tenant=s["tenant"],
            location=s["location"],
            staff_member=s["staff"],
            customer=s["customer"],
            service=s["service"],
            start_at=future_slot,
            end_at=future_slot + timedelta(minutes=30),
            expires_at=past,  # already expired
        )
        self._make_payment(s, hold)
        with self.assertRaises(BookingStateError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        hold.refresh_from_db()
        self.assertEqual(hold.status, BookingHold.Status.EXPIRED)

    # ---- test 11: released hold does not confirm ----
    def test_11_released_hold_does_not_confirm(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        hold.status = BookingHold.Status.RELEASED
        hold.save(update_fields=["status"])
        with self.assertRaises(BookingStateError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 12: cross-tenant payment mismatch does not confirm ----
    def test_12_cross_tenant_payment_does_not_confirm(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold, tenant=s["other_tenant"])
        with self.assertRaises(BookingNotFoundError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 13: conflict revalidation blocks confirmation if slot became unavailable ----
    def test_13_conflict_revalidation_blocks_confirmation(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        BookingHold.objects.create(
            tenant=s["tenant"],
            location=s["location"],
            staff_member=s["staff"],
            customer=s["customer"],
            service=s["service"],
            start_at=hold.start_at,
            end_at=hold.end_at,
            expires_at=s["now"] + timedelta(hours=1),
            status=BookingHold.Status.ACTIVE,
        )
        with self.assertRaises(BookingConflictError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 14: no unrelated Payment can confirm a hold (wrong context_type) ----
    def test_14_unrelated_payment_cannot_confirm(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(
            s, hold,
            status=Payment.Status.SUCCEEDED,
            context_type=Payment.ContextType.ORDER,
            context_id=99999,
        )
        with self.assertRaises(BookingValidationError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    # ---- test 15: hold without payment raises error ----
    def test_15_no_payment_on_hold_raises_error(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        with self.assertRaises(BookingValidationError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

    def test_16_booking_times_exclude_hold_buffers(self):
        s = _make_setup()
        s["service"].buffer_before_minutes = 10
        s["service"].buffer_after_minutes = 5
        s["service"].save(update_fields=["buffer_before_minutes", "buffer_after_minutes"])
        visible_start = s["now"] + timedelta(hours=2)
        visible_end = visible_start + timedelta(minutes=s["service"].duration_minutes)
        hold = self._make_active_hold(
            s,
            start_at=visible_start - timedelta(minutes=10),
            end_at=visible_end + timedelta(minutes=5),
        )
        self._make_payment(s, hold)

        booking = confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])
        line = booking.services.get()

        self.assertEqual(booking.start_at, visible_start)
        self.assertEqual(booking.end_at, visible_end)
        self.assertEqual(line.buffer_before_minutes_snapshot, 10)
        self.assertEqual(line.buffer_after_minutes_snapshot, 5)

    def test_17_payment_amount_over_subtotal_is_rejected(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        payment = self._make_payment(s, hold)
        payment.amount = s["service"].price + Decimal("0.01")
        payment.save(update_fields=["amount"])

        with self.assertRaises(BookingValidationError):
            confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

        self.assertEqual(Booking.objects.count(), 0)

    def test_18_expiry_is_rechecked_after_locked_reload(self):
        s = _make_setup()
        hold = self._make_active_hold(s)
        self._make_payment(s, hold)
        before_expiry = hold.expires_at - timedelta(seconds=1)
        after_expiry = hold.expires_at + timedelta(seconds=1)

        with patch("apps.bookings.domain.timezone.now", side_effect=[before_expiry, after_expiry]):
            with self.assertRaises(BookingStateError):
                confirm_paid_booking_hold(hold_id=hold.pk, tenant_id=s["tenant"])

        self.assertEqual(Booking.objects.count(), 0)
