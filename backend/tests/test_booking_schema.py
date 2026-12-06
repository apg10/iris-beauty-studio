"""Focused model tests for TASK-018B booking schema."""

from datetime import UTC, datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TestCase

from apps.accounts.models import User
from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingService,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class BookingSchemaTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Booking Shop",
            slug="booking-shop",
            legal_name="Booking Shop LLC",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Booking Shop",
            slug="other-booking-shop",
            legal_name="Other Booking Shop LLC",
        )
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.other_location = Location.objects.create(tenant=self.other_tenant, name="Other")
        self.user = User.objects.create_user(email="owner@example.com", password="secret")
        self.staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alex",
            is_bookable=True,
        )
        self.other_staff = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Alex",
            is_bookable=True,
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Sam",
            email="sam@example.com",
        )
        self.other_customer = Customer.objects.create(
            tenant=self.other_tenant,
            first_name="Other Sam",
        )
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

    def booking(self, *, save=True, **overrides):
        values = {
            "tenant": self.tenant,
            "location": self.location,
            "customer": self.customer,
            "staff_member": self.staff,
            "start_at": datetime(2026, 8, 17, 9, 0, tzinfo=UTC),
            "end_at": datetime(2026, 8, 17, 10, 10, tzinfo=UTC),
            "total_duration_minutes": 60,
            "subtotal_amount": Decimal("30.00"),
            "deposit_required_amount": Decimal("10.00"),
            "deposit_paid_amount": Decimal("0.00"),
            "remaining_amount": Decimal("30.00"),
            "currency": "USD",
            "booking_policy_snapshot": {"deposit_type": "FIXED", "deposit_value": "10.00"},
            "created_by_type": Booking.CreatedByType.ADMIN,
            "created_by_user": self.user,
        }
        values.update(overrides)
        return Booking.objects.create(**values) if save else Booking(**values)

    def hold(self, **overrides):
        values = {
            "tenant": self.tenant,
            "location": self.location,
            "customer": self.customer,
            "staff_member": self.staff,
            "service": self.service,
            "start_at": datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            "end_at": datetime(2026, 8, 17, 11, 10, tzinfo=UTC),
            "expires_at": datetime(2026, 8, 17, 9, 10, tzinfo=UTC),
        }
        values.update(overrides)
        return BookingHold.objects.create(**values)

    def test_booking_defaults_and_policy_snapshot(self):
        booking = self.booking()

        self.assertEqual(booking.status, Booking.Status.DRAFT)
        self.assertEqual(booking.booking_policy_snapshot["deposit_type"], "FIXED")
        self.assertEqual(booking.deposit_paid_amount, Decimal("0.00"))

    def test_booking_requires_aware_valid_time_and_same_tenant_relations(self):
        invalid = Booking(
            tenant=self.tenant,
            location=self.other_location,
            customer=self.customer,
            staff_member=self.staff,
            start_at=datetime(2026, 8, 17, 10, 0),  # noqa: DTZ001
            end_at=datetime(2026, 8, 17, 9, 0),  # noqa: DTZ001
            total_duration_minutes=60,
            created_by_type=Booking.CreatedByType.ADMIN,
        )

        with self.assertRaises(ValidationError) as context:
            invalid.full_clean()

        self.assertIn("end_at", context.exception.error_dict)
        self.assertIn("location", context.exception.error_dict)

    def test_booking_money_constraints_reject_invalid_deposit_order(self):
        invalid = self.booking(
            save=False,
            deposit_required_amount=Decimal("10.00"),
            deposit_paid_amount=Decimal("11.00"),
        )

        with self.assertRaises(ValidationError):
            invalid.full_clean()

    def test_booking_service_stores_historical_snapshots(self):
        booking = self.booking()
        line = BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot="Classic Cut",
            price_snapshot=Decimal("30.00"),
            duration_minutes_snapshot=60,
            buffer_before_minutes_snapshot=5,
            buffer_after_minutes_snapshot=5,
        )

        self.assertEqual(line.service_name_snapshot, "Classic Cut")
        self.assertEqual(line.buffer_after_minutes_snapshot, 5)

    def test_booking_service_rejects_cross_tenant_service(self):
        booking = self.booking()
        line = BookingService(
            booking=booking,
            service=self.other_service,
            service_name_snapshot="Other Cut",
            price_snapshot=Decimal("20.00"),
            duration_minutes_snapshot=30,
        )

        with self.assertRaises(ValidationError):
            line.full_clean()

    def test_status_history_is_append_only_and_protects_booking_delete(self):
        booking = self.booking()
        history = BookingStatusHistory.objects.create(
            booking=booking,
            from_status=Booking.Status.DRAFT,
            to_status=Booking.Status.AWAITING_PAYMENT,
            changed_by_user=self.user,
            reason="Deposit required",
        )

        self.assertEqual(history.to_status, Booking.Status.AWAITING_PAYMENT)
        with self.assertRaises(ProtectedError):
            booking.delete()

    def test_hold_payment_is_nullable(self):
        hold = self.hold()

        self.assertEqual(hold.status, BookingHold.Status.ACTIVE)
        self.assertTrue(hasattr(hold, "payment_id"))
        self.assertIsNone(hold.payment_id)

    def test_hold_validates_time_and_tenant_relations(self):
        invalid = BookingHold(
            tenant=self.tenant,
            location=self.other_location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 9, 0, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 10, 10, tzinfo=UTC),
        )

        with self.assertRaises(ValidationError) as context:
            invalid.full_clean()

        self.assertIn("end_at", context.exception.error_dict)
        self.assertIn("location", context.exception.error_dict)

    def test_hold_can_link_booking_without_payment(self):
        booking = self.booking()
        hold = self.hold(booking=booking, status=BookingHold.Status.CONFIRMED)

        self.assertEqual(hold.booking_id, booking.pk)
        self.assertEqual(hold.status, BookingHold.Status.CONFIRMED)
        self.assertIsNone(hold.payment_id)

    def test_booking_history_user_is_nullable(self):
        booking = self.booking()
        history = BookingStatusHistory.objects.create(
            booking=booking,
            to_status=Booking.Status.DRAFT,
        )

        self.assertIsNone(history.changed_by_user_id)


class BookingHoldPaymentTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Payment Shop",
            slug="payment-shop",
            legal_name="Payment Shop LLC",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Payment Shop",
            slug="other-payment-shop",
            legal_name="Other Payment Shop LLC",
        )
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.user = User.objects.create_user(email="owner@example.com", password="secret")
        self.staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alex",
            is_bookable=True,
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Sam",
        )
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Classic Cut",
            price=Decimal("30.00"),
            duration_minutes=60,
        )
        self.same_tenant_payment = Payment.objects.create(
            tenant=self.tenant,
            context_type=Payment.ContextType.BOOKING,
            context_id=123,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.CASH,
            amount=Decimal("10.00"),
            currency="USD",
        )
        self.other_tenant_payment = Payment.objects.create(
            tenant=self.other_tenant,
            context_type=Payment.ContextType.BOOKING,
            context_id=456,
            payment_purpose=Payment.Purpose.FULL_PAYMENT,
            provider=Payment.Provider.CASH,
            amount=Decimal("20.00"),
            currency="USD",
        )

    def test_hold_can_exist_without_payment(self):
        hold = BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 10, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 9, 10, tzinfo=UTC),
        )

        self.assertIsNone(hold.payment_id)
        hold.full_clean()

    def test_hold_can_link_to_same_tenant_payment(self):
        hold = BookingHold(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 10, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 9, 10, tzinfo=UTC),
            payment=self.same_tenant_payment,
        )

        hold.full_clean()
        hold.save()
        self.assertEqual(hold.payment_id, self.same_tenant_payment.pk)

    def test_hold_rejects_cross_tenant_payment(self):
        hold = BookingHold(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 17, 11, 10, tzinfo=UTC),
            expires_at=datetime(2026, 8, 17, 9, 10, tzinfo=UTC),
            payment=self.other_tenant_payment,
        )

        with self.assertRaises(ValidationError) as context:
            hold.full_clean()

        self.assertIn("payment", context.exception.error_dict)
