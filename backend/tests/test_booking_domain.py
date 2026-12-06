"""Focused tests for TASK-018C hold and conflict domain primitives."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.test import TestCase

from apps.bookings.domain import (
    BookingConflictError,
    BookingStateError,
    BookingValidationError,
    confirm_booking_hold,
    create_booking_hold,
    expire_active_holds,
    release_booking_hold,
    transition_booking_status,
)
from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingPolicy,
    BookingService,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class BookingDomainTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Domain Shop", slug="domain-shop", legal_name="Domain Shop LLC")
        self.other_tenant = Tenant.objects.create(name="Other Domain", slug="other-domain", legal_name="Other Domain LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="Sam")
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        # Tenant default policy required for compute_booking_hold_quote
        self.default_policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("10.00"),
            payment_timeout_minutes=720,
            is_default=True,
        )
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Classic Cut",
            price=Decimal("30.00"),
            duration_minutes=60,
        )
        self.now = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
        self.start = datetime(2026, 8, 17, 10, 0, tzinfo=UTC)
        self.end = datetime(2026, 8, 17, 11, 0, tzinfo=UTC)

    def create_hold(self, **overrides):
        values = {
            "tenant": self.tenant,
            "location": self.location,
            "staff_member": self.staff,
            "service": self.service,
            "customer": self.customer,
            "start_at": self.start,
            "end_at": self.end,
            "expires_at": self.now + timedelta(minutes=10),
            "now": self.now,
        }
        values.update(overrides)
        return create_booking_hold(**values)

    def create_booking(self, *, status=Booking.Status.CONFIRMED, start=None, end=None):
        return Booking.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            status=status,
            start_at=start or self.start,
            end_at=end or self.end,
            total_duration_minutes=60,
            subtotal_amount=Decimal("30.00"),
            created_by_type=Booking.CreatedByType.ADMIN,
        )

    def test_create_hold_revalidates_and_persists_active_hold(self):
        hold = self.create_hold()

        self.assertEqual(hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(hold.staff_member_id, self.staff.pk)

    def test_overlapping_active_hold_blocks_new_hold(self):
        self.create_hold()

        with self.assertRaises(BookingConflictError):
            self.create_hold(start_at=self.start + timedelta(minutes=30))

    def test_blocking_booking_statuses_conflict_and_non_blocking_statuses_do_not(self):
        for status in (
            Booking.Status.AWAITING_PAYMENT,
            Booking.Status.CONFIRMED,
            Booking.Status.CHECKED_IN,
            Booking.Status.IN_SERVICE,
            Booking.Status.COMPLETED,
        ):
            self.create_booking(status=status)
            with self.assertRaises(BookingConflictError):
                self.create_hold()
            Booking.objects.all().delete()

        for status in (Booking.Status.CANCELLED, Booking.Status.NO_SHOW, Booking.Status.EXPIRED):
            self.create_booking(status=status)
            hold = self.create_hold()
            self.assertEqual(hold.status, BookingHold.Status.ACTIVE)
            Booking.objects.all().delete()
            BookingHold.objects.all().delete()

    def test_expired_active_hold_does_not_conflict(self):
        BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            service=self.service,
            customer=self.customer,
            start_at=self.start,
            end_at=self.end,
            expires_at=self.now - timedelta(minutes=1),
        )

        hold = self.create_hold()
        self.assertEqual(hold.status, BookingHold.Status.ACTIVE)

    def test_unlinked_confirmed_hold_does_not_create_nullable_lock_join(self):
        existing = self.create_hold()
        existing.status = BookingHold.Status.CONFIRMED
        existing.save(update_fields=["status"])

        replacement = self.create_hold()

        self.assertEqual(replacement.status, BookingHold.Status.ACTIVE)

    def test_expire_active_holds_only_changes_expired_rows(self):
        expired = BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            service=self.service,
            customer=self.customer,
            start_at=self.start,
            end_at=self.end,
            expires_at=self.now - timedelta(seconds=1),
        )
        active = self.create_hold(start_at=self.start + timedelta(hours=2), end_at=self.end + timedelta(hours=2))

        count = expire_active_holds(now=self.now, tenant_id=self.tenant)

        self.assertEqual(count, 1)
        expired.refresh_from_db()
        active.refresh_from_db()
        self.assertEqual(expired.status, BookingHold.Status.EXPIRED)
        self.assertEqual(active.status, BookingHold.Status.ACTIVE)

    def test_release_requires_active_hold(self):
        hold = self.create_hold()
        released = release_booking_hold(hold_id=hold.pk, tenant_id=self.tenant)
        self.assertEqual(released.status, BookingHold.Status.RELEASED)

        with self.assertRaises(BookingStateError):
            release_booking_hold(hold_id=hold.pk, tenant_id=self.tenant)

    def test_confirm_requires_matching_confirmed_booking(self):
        hold = self.create_hold()
        booking = self.create_booking(status=Booking.Status.DRAFT)
        with self.assertRaises(BookingStateError):
            confirm_booking_hold(hold_id=hold.pk, tenant_id=self.tenant, booking=booking, now=self.now)

        booking.status = Booking.Status.CONFIRMED
        booking.save(update_fields=["status"])
        BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot=self.service.name,
            price_snapshot=self.service.price,
            duration_minutes_snapshot=self.service.duration_minutes,
        )
        confirmed = confirm_booking_hold(
            hold_id=hold.pk,
            tenant_id=self.tenant,
            booking=booking,
            now=self.now,
        )
        self.assertEqual(confirmed.status, BookingHold.Status.CONFIRMED)
        self.assertEqual(confirmed.booking_id, booking.pk)

    def test_confirm_rejects_customer_mismatch(self):
        hold = self.create_hold()
        booking = self.create_booking()
        BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot=self.service.name,
            price_snapshot=self.service.price,
            duration_minutes_snapshot=self.service.duration_minutes,
        )
        other_customer = Customer.objects.create(tenant=self.tenant, first_name="Other")
        hold.customer = other_customer
        hold.save(update_fields=["customer"])

        with self.assertRaises(BookingValidationError):
            confirm_booking_hold(hold_id=hold.pk, tenant_id=self.tenant, booking=booking, now=self.now)

    def test_confirm_rejects_service_mismatch(self):
        other_category = ServiceCategory.objects.create(tenant=self.tenant, name="Other Cuts")
        other_service = Service.objects.create(
            tenant=self.tenant,
            category=other_category,
            name="Other Cut",
            price=Decimal("25.00"),
            duration_minutes=45,
        )
        hold = self.create_hold(service=other_service)
        booking = self.create_booking()
        BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot=self.service.name,
            price_snapshot=self.service.price,
            duration_minutes_snapshot=self.service.duration_minutes,
        )

        with self.assertRaises(BookingValidationError):
            confirm_booking_hold(hold_id=hold.pk, tenant_id=self.tenant, booking=booking, now=self.now)

    def test_confirm_rejects_customerless_hold_for_customer_booking(self):
        hold = self.create_hold(customer=None)
        booking = self.create_booking()
        BookingService.objects.create(
            booking=booking,
            service=self.service,
            service_name_snapshot=self.service.name,
            price_snapshot=self.service.price,
            duration_minutes_snapshot=self.service.duration_minutes,
        )

        with self.assertRaises(BookingValidationError):
            confirm_booking_hold(hold_id=hold.pk, tenant_id=self.tenant, booking=booking, now=self.now)

    def test_confirm_rejects_booking_with_extra_service(self):
        extra_category = ServiceCategory.objects.create(tenant=self.tenant, name="Extra Cuts")
        extra_service = Service.objects.create(
            tenant=self.tenant,
            category=extra_category,
            name="Extra Cut",
            price=Decimal("15.00"),
            duration_minutes=20,
        )
        hold = self.create_hold()
        booking = self.create_booking()
        for service in (self.service, extra_service):
            BookingService.objects.create(
                booking=booking,
                service=service,
                service_name_snapshot=service.name,
                price_snapshot=service.price,
                duration_minutes_snapshot=service.duration_minutes,
            )

        with self.assertRaises(BookingValidationError):
            confirm_booking_hold(hold_id=hold.pk, tenant_id=self.tenant, booking=booking, now=self.now)

    def test_cross_tenant_hold_inputs_are_rejected(self):
        other_location = Location.objects.create(tenant=self.other_tenant, name="Other")
        with self.assertRaises(BookingValidationError):
            self.create_hold(location=other_location)

    def test_new_hold_requires_aware_valid_datetimes_and_future_expiry(self):
        with self.assertRaises(BookingValidationError):
            self.create_hold(start_at=datetime(2026, 8, 17, 10, 0))  # noqa: DTZ001
        with self.assertRaises(BookingValidationError):
            self.create_hold(expires_at=self.now)

    def test_transition_booking_status_records_history(self):
        booking = self.create_booking()

        checked_in = transition_booking_status(
            booking_id=booking.pk,
            tenant_id=self.tenant,
            to_status=Booking.Status.CHECKED_IN,
            reason="arrived",
            now=self.start,
        )

        self.assertEqual(checked_in.status, Booking.Status.CHECKED_IN)
        history = BookingStatusHistory.objects.get(booking=booking)
        self.assertEqual(history.from_status, Booking.Status.CONFIRMED)
        self.assertEqual(history.to_status, Booking.Status.CHECKED_IN)
        self.assertEqual(history.reason, "arrived")

    def test_transition_booking_status_rejects_invalid_order(self):
        booking = self.create_booking()

        with self.assertRaises(BookingStateError):
            transition_booking_status(
                booking_id=booking.pk,
                tenant_id=self.tenant,
                to_status=Booking.Status.COMPLETED,
                now=self.start,
            )

        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(BookingStatusHistory.objects.filter(booking=booking).count(), 0)

    def test_no_show_cannot_be_marked_before_start(self):
        booking = self.create_booking()

        with self.assertRaises(BookingStateError):
            transition_booking_status(
                booking_id=booking.pk,
                tenant_id=self.tenant,
                to_status=Booking.Status.NO_SHOW,
                now=self.start - timedelta(minutes=1),
            )

        marked = transition_booking_status(
            booking_id=booking.pk,
            tenant_id=self.tenant,
            to_status=Booking.Status.NO_SHOW,
            reason="missed appointment",
            now=self.start,
        )
        self.assertEqual(marked.status, Booking.Status.NO_SHOW)
        self.assertEqual(marked.no_show_reason, "missed appointment")


class BookingHoldBatchExpiryTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Batch Shop", slug="batch-shop", legal_name="Batch Shop LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="Sam")
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        # Tenant default policy required for compute_booking_hold_quote
        BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("10.00"),
            payment_timeout_minutes=720,
            is_default=True,
        )
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Classic Cut",
            price=Decimal("30.00"),
            duration_minutes=60,
        )

    def test_batch_size_one_expires_at_most_one_per_call(self):
        """With batch_size=1 each invocation expires at most one hold; repeated calls expire all."""
        now = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
        expired_holds = []
        for i in range(5):
            hold = BookingHold.objects.create(
                tenant=self.tenant,
                location=self.location,
                staff_member=self.staff,
                service=self.service,
                customer=self.customer,
                start_at=datetime(2026, 8, 17, 10, 0, tzinfo=UTC),
                end_at=datetime(2026, 8, 17, 11, 0, tzinfo=UTC),
                expires_at=now - timedelta(minutes=i + 1),
            )
            expired_holds.append(hold)

        total_expired = 0
        while True:
            count = expire_active_holds(now=now, tenant_id=self.tenant.pk, batch_size=1)
            total_expired += count
            if count == 0:
                break

        self.assertEqual(total_expired, 5)
        for hold in expired_holds:
            hold.refresh_from_db()
            self.assertEqual(hold.status, BookingHold.Status.EXPIRED)

    def test_batch_size_zero_raises_validation_error(self):
        """batch_size=0 raises BookingValidationError."""
        now = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
        with self.assertRaises(BookingValidationError) as ctx:
            expire_active_holds(now=now, batch_size=0)
        self.assertIn("batch_size", str(ctx.exception).lower())


class BookingHoldQuoteComputeTest(TestCase):
    """compute_booking_hold_quote produces correct frozen snapshots."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Quote Shop", slug="quote-shop", legal_name="Quote Shop LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        # Tenant default policy: FIXED deposit of 10.00
        self.default_policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("10.00"),
            payment_timeout_minutes=720,
            is_default=True,
        )
        # Service with percentage policy overriding tenant default
        self.service_pct = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Premium Cut",
            price=Decimal("50.00"),
            duration_minutes=60,
            currency="USD",
            booking_policy=BookingPolicy.objects.create(
                tenant=self.tenant,
                name="Service Pct Policy",
                deposit_type=BookingPolicy.DepositType.PERCENTAGE,
                deposit_value=Decimal("40.00"),
                payment_timeout_minutes=360,
                is_default=False,
            ),
        )
        # Service with no policy FK — falls back to tenant default
        self.service_no_policy = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Basic Trim",
            price=Decimal("8.00"),
            duration_minutes=20,
            currency="USD",
            booking_policy=None,
        )

    def test_service_percentage_overrides_tenant_default(self):
        """Service-specific percentage policy overrides tenant default."""
        from apps.bookings.domain import compute_booking_hold_quote

        quote = compute_booking_hold_quote(tenant=self.tenant, service=self.service_pct)

        # Subtotal comes from service price
        self.assertEqual(quote.subtotal_amount, Decimal("50.00"))
        self.assertEqual(quote.service_price_snapshot, Decimal("50.00"))
        self.assertEqual(quote.currency, "USD")

        # due_now = 50 * 40 / 100 = 20.00 (HALF_UP rounding)
        self.assertEqual(quote.due_now_amount, Decimal("20.00"))
        # remaining = 50 - 20 = 30.00
        self.assertEqual(quote.remaining_amount, Decimal("30.00"))

        # Policy snapshot reflects the service-level policy
        snap = quote.booking_policy_snapshot
        self.assertEqual(snap["source"], "service_policy")
        self.assertEqual(snap["deposit_type"], BookingPolicy.DepositType.PERCENTAGE)
        self.assertEqual(snap["deposit_value"], "40.00")
        self.assertEqual(snap["payment_timeout_minutes"], 360)

        # Snapshot must be JSON serializable
        json.dumps(quote.booking_policy_snapshot)

    def test_tenant_default_fixed_used_when_service_has_no_policy(self):
        """Tenant default FIXED policy is used; due-now capped by subtotal."""
        from apps.bookings.domain import (
            BookingValidationError,
            compute_booking_hold_quote,
        )

        quote = compute_booking_hold_quote(tenant=self.tenant, service=self.service_no_policy)

        # Subtotal from service price
        self.assertEqual(quote.subtotal_amount, Decimal("8.00"))
        self.assertEqual(quote.service_price_snapshot, Decimal("8.00"))

        # deposit_value=10 but subtotal=8 → due_now = min(8, 10) = 8
        self.assertEqual(quote.due_now_amount, Decimal("8.00"))
        self.assertEqual(quote.remaining_amount, Decimal("0.00"))

        # Snapshot reflects tenant default source
        snap = quote.booking_policy_snapshot
        self.assertEqual(snap["source"], "tenant_default")
        self.assertEqual(snap["deposit_type"], BookingPolicy.DepositType.FIXED)
        self.assertEqual(snap["deposit_value"], "10.00")
        self.assertEqual(snap["payment_timeout_minutes"], 720)

        # ---- subtest: cross-tenant declared policy raises, does not fall back --
        other_tenant = Tenant.objects.create(name="Other Shop", slug="other-shop", legal_name="Other LLC")
        other_policy = BookingPolicy.objects.create(
            tenant=other_tenant,
            name="Other Policy",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("5.00"),
            is_default=False,
        )
        cross_service = Service.objects.create(
            tenant=self.tenant,
            category=ServiceCategory.objects.get(tenant=self.tenant),
            name="Cross Tenant Svc",
            price=Decimal("30.00"),
            duration_minutes=30,
            currency="USD",
            booking_policy=other_policy,  # FK points to another tenant
        )

        with self.subTest("cross-tenant declared policy raises"):
            with self.assertRaises(BookingValidationError) as ctx:
                compute_booking_hold_quote(tenant=self.tenant, service=cross_service)
            self.assertIn("missing or cross-tenant", str(ctx.exception))


class BookingHoldQuotePersistTest(TestCase):
    """Two focused regression tests for frozen hold-quote persistence in create_booking_hold()."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Quote Persist Shop", slug="quote-persist-shop", legal_name="Quote Persist LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        # Tenant default policy: FULL deposit so due_now == subtotal
        BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.FULL,
            deposit_value=Decimal("0.00"),
            payment_timeout_minutes=720,
            is_default=True,
        )
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Classic Cut",
            price=Decimal("30.00"),
            duration_minutes=60,
            currency="USD",
        )
        self.now = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
        self.start = datetime(2026, 8, 17, 10, 0, tzinfo=UTC)
        self.end = datetime(2026, 8, 17, 11, 0, tzinfo=UTC)

    def test_customer_hold_persists_complete_frozen_quote(self):
        """A hold with a customer must have every snapshot field populated from server values."""
        customer = Customer.objects.create(tenant=self.tenant, first_name="Sam")
        hold = create_booking_hold(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            service=self.service,
            customer=customer,
            start_at=self.start,
            end_at=self.end,
            expires_at=self.now + timedelta(minutes=10),
            now=self.now,
        )

        self.assertIsNotNone(hold.service_name_snapshot)
        self.assertEqual(hold.service_name_snapshot, "Classic Cut")

        self.assertIsNotNone(hold.service_price_snapshot)
        self.assertEqual(hold.service_price_snapshot, Decimal("30.00"))

        self.assertIsNotNone(hold.duration_minutes_snapshot)
        self.assertEqual(hold.duration_minutes_snapshot, 60)

        self.assertEqual(hold.currency, "USD")

        self.assertIsNotNone(hold.subtotal_amount)
        self.assertEqual(hold.subtotal_amount, Decimal("30.00"))

        # FULL deposit → due_now == subtotal
        self.assertEqual(hold.due_now_amount, Decimal("30.00"))
        self.assertEqual(hold.remaining_amount, Decimal("0.00"))

        self.assertIsNotNone(hold.booking_policy_snapshot)
        snap = hold.booking_policy_snapshot
        self.assertEqual(snap["source"], "tenant_default")
        self.assertEqual(snap["deposit_type"], BookingPolicy.DepositType.FULL)

    def test_customerless_hold_persists_all_null_legacy_quote(self):
        """A hold without a customer must retain legacy all-NULL quote fields."""
        hold = create_booking_hold(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            service=self.service,
            customer=None,
            start_at=self.start,
            end_at=self.end,
            expires_at=self.now + timedelta(minutes=10),
            now=self.now,
        )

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


class BookingHoldExpiryDeriveTest(TestCase):
    """Two focused tests for expires_at derivation from the frozen quote policy."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Expiry Derive Shop",
            slug="expiry-derive-shop",
            legal_name="Expiry Derive LLC",
        )
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.staff = StaffMember.objects.create(
            tenant=self.tenant, display_name="Alex", is_bookable=True
        )
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        # FIXED deposit policy with payment_timeout_minutes=720 (12 hours)
        BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("10.00"),
            payment_timeout_minutes=720,
            is_default=True,
        )
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Classic Cut",
            price=Decimal("30.00"),
            duration_minutes=60,
            currency="USD",
        )
        self.now = datetime(2026, 8, 17, 8, 0, tzinfo=UTC)
        self.start = datetime(2026, 8, 17, 10, 0, tzinfo=UTC)
        self.end = datetime(2026, 8, 17, 11, 0, tzinfo=UTC)

    def test_customer_hold_without_expires_at_derives_expiry_and_persists_quote(self):
        """Customer hold without expires_at derives expiry from the frozen policy
        snapshot and persists a complete quote."""
        customer = Customer.objects.create(tenant=self.tenant, first_name="Sam")
        hold = create_booking_hold(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            service=self.service,
            customer=customer,
            start_at=self.start,
            end_at=self.end,
            expires_at=None,  # <-- omitted
            now=self.now,
        )

        # Expiry derived: now + payment_timeout_minutes (720)
        expected_expiry = self.now + timedelta(minutes=720)
        self.assertEqual(hold.expires_at, expected_expiry)

        # Complete frozen quote persisted
        self.assertIsNotNone(hold.service_name_snapshot)
        self.assertEqual(hold.service_name_snapshot, "Classic Cut")
        self.assertIsNotNone(hold.service_price_snapshot)
        self.assertEqual(hold.service_price_snapshot, Decimal("30.00"))
        self.assertIsNotNone(hold.duration_minutes_snapshot)
        self.assertEqual(hold.duration_minutes_snapshot, 60)
        self.assertEqual(hold.currency, "USD")
        self.assertIsNotNone(hold.subtotal_amount)
        self.assertEqual(hold.subtotal_amount, Decimal("30.00"))
        # FIXED deposit_value=10 but subtotal=30 → due_now=min(30,10)=10
        self.assertEqual(hold.due_now_amount, Decimal("10.00"))
        self.assertEqual(hold.remaining_amount, Decimal("20.00"))
        self.assertIsNotNone(hold.booking_policy_snapshot)
        snap = hold.booking_policy_snapshot
        self.assertEqual(snap["source"], "tenant_default")
        self.assertEqual(snap["deposit_type"], BookingPolicy.DepositType.FIXED)
        self.assertEqual(snap["payment_timeout_minutes"], 720)

    def test_customerless_hold_without_expires_at_raises_validation_error(self):
        """Customerless hold without expires_at raises BookingValidationError."""
        with self.assertRaises(BookingValidationError) as ctx:
            create_booking_hold(
                tenant=self.tenant,
                location=self.location,
                staff_member=self.staff,
                service=self.service,
                customer=None,  # customerless
                start_at=self.start,
                end_at=self.end,
                expires_at=None,  # <-- omitted
                now=self.now,
            )

        self.assertIn("expires_at", str(ctx.exception).lower())
