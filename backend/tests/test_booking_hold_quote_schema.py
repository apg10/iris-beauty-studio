"""
Frozen hold quote schema — two focused regression tests.

Test 1: Legacy all-NULL quote persists (validation + DB insert).
Test 2: Partial quote rejected; complete valid quote persists; invalid
         complete financial quote fails with database IntegrityError.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase, TransactionTestCase

from apps.bookings.models import BookingHold
from apps.customers.models import Customer
from apps.services.models import Service
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


def _fixture(tenant: Tenant):
    """Return (location, customer, service, staff_member) for the given tenant."""
    location = Location.objects.create(tenant=tenant, name="Main")
    customer = Customer.objects.create(
        tenant=tenant,
        first_name="Alice",
        last_name="Smith",
        email="alice@example.com",
        phone="+15550000001",
    )
    service = Service.objects.create(
        tenant=tenant,
        name="Haircut",
        price=Decimal("25.00"),
        duration_minutes=30,
    )
    staff_member = StaffMember.objects.create(
        tenant=tenant,
        display_name="Bob Jones",
    )
    return location, customer, service, staff_member


# ---------------------------------------------------------------------------
# Test 1 — Legacy all-NULL quote persists
# ---------------------------------------------------------------------------

class LegacyQuoteTest(TestCase):
    """Legacy holds (all snapshot fields NULL) must remain valid."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Legacy Salon")
        self.location, self.customer, self.service, self.staff = _fixture(
            self.tenant
        )

    def test_legacy_all_null_persists(self):
        """A hold with every snapshot field NULL passes full_clean and DB insert."""
        hold = BookingHold(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at="2026-10-01T10:00:00+00:00",
            end_at="2026-10-01T10:30:00+00:00",
            expires_at="2026-10-01T11:00:00+00:00",
        )
        hold.full_clean()  # no ValidationError
        hold.save()
        self.assertIsNotNone(hold.id)
        hold.refresh_from_db()
        for field in (
            "service_name_snapshot",
            "service_price_snapshot",
            "duration_minutes_snapshot",
            "currency",
            "subtotal_amount",
            "due_now_amount",
            "remaining_amount",
            "booking_policy_snapshot",
        ):
            self.assertIsNone(getattr(hold, field))


# ---------------------------------------------------------------------------
# Test 2 — Partial rejected, complete valid persists, invalid fails with IntegrityError
# ---------------------------------------------------------------------------

class QuoteFinancialTest(TransactionTestCase):
    """Partial quotes rejected; complete financial invariants enforced at DB level."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Financial Salon")
        self.location, self.customer, self.service, self.staff = _fixture(
            self.tenant
        )

    def test_quote_invariants(self):
        subtests = []

        # 2a. Partial quote -> rejected (XOR constraint)
        partial = BookingHold(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at="2026-10-01T10:00:00+00:00",
            end_at="2026-10-01T10:30:00+00:00",
            expires_at="2026-10-01T11:00:00+00:00",
            service_name_snapshot="Haircut",  # partial -> XOR violation
        )
        with self.assertRaises(ValidationError):
            partial.full_clean()
        subtests.append("partial_rejected")

        # 2b. Complete valid quote -> persists through DB insert
        valid = BookingHold(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at="2026-10-01T12:00:00+00:00",
            end_at="2026-10-01T12:30:00+00:00",
            expires_at="2026-10-01T13:00:00+00:00",
            service_name_snapshot="Haircut",
            service_price_snapshot=Decimal("25.00"),
            duration_minutes_snapshot=30,
            buffer_before_minutes_snapshot=0,
            buffer_after_minutes_snapshot=0,
            currency="USD",
            subtotal_amount=Decimal("25.00"),
            due_now_amount=Decimal("10.00"),
            remaining_amount=Decimal("15.00"),
            booking_policy_snapshot={"type": "deposit"},
        )
        valid.full_clean()
        valid.save()
        self.assertIsNotNone(valid.id)
        subtests.append("complete_valid_persists")

        # 2c. Complete invalid financial -> IntegrityError at DB level
        # Violates the sum invariant (due_now + remaining != subtotal) while
        # still satisfying non-negative and deposit_order constraints.
        invalid = BookingHold(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at="2026-10-01T14:00:00+00:00",
            end_at="2026-10-01T14:30:00+00:00",
            expires_at="2026-10-01T15:00:00+00:00",
            service_name_snapshot="Haircut",
            service_price_snapshot=Decimal("25.00"),
            duration_minutes_snapshot=30,
            buffer_before_minutes_snapshot=0,
            buffer_after_minutes_snapshot=0,
            currency="USD",
            subtotal_amount=Decimal("25.00"),
            due_now_amount=Decimal("10.00"),  # <= subtotal (deposit_order OK)
            remaining_amount=Decimal("5.00"),  # non-negative; 10 + 5 != 25 -> sum invariant fails
            booking_policy_snapshot={"type": "deposit"},
        )
        # Bypass application-level clean() to test the DB constraint directly
        with self.assertRaises(IntegrityError):
            invalid.save_base(raw=True)
        subtests.append("complete_invalid_integrity_error")

        # Report all subtests passed
        self.assertEqual(subtests, ["partial_rejected", "complete_valid_persists", "complete_invalid_integrity_error"])
