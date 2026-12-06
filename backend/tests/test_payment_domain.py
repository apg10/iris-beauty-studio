"""Unit tests for the payment intent domain service."""

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.bookings.domain import (
    BookingNotFoundError,
    BookingStateError,
    BookingValidationError,
)
from apps.bookings.models import BookingHold, BookingPolicy
from apps.customers.models import Customer
from apps.payments.domain import (
    PaymentIntentResult,
    PaymentProviderConfigurationError,
    create_booking_hold_payment_intent,
)
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


def _setup():
    tenant = Tenant.objects.create(name="Hold Shop", slug="hold-shop", legal_name="Hold Shop LLC")
    user = get_user_model().objects.create_user(email="owner@hold.test", password="sec")
    TenantMembership.objects.create(tenant=tenant, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
    location = Location.objects.create(tenant=tenant, name="Main")
    customer = Customer.objects.create(tenant=tenant, first_name="Sam")
    staff = StaffMember.objects.create(tenant=tenant, display_name="Test", is_bookable=True)
    StaffLocation.objects.create(staff_member=staff, location=location)
    policy = BookingPolicy.objects.create(
        tenant=tenant, name="Default", deposit_type=BookingPolicy.DepositType.NONE, is_default=True
    )
    cat = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
    service = Service.objects.create(
        tenant=tenant, category=cat, name="Cut", price=Decimal("100.00"), duration_minutes=60
    )
    now = datetime.now(tz=UTC)
    hold = BookingHold.objects.create(
        tenant=tenant, location=location, customer=customer, staff_member=staff, service=service,
        start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
        expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
    )
    return tenant, user, location, customer, staff, policy, service, hold


class PaymentIntentDomainTest(TestCase):

    def setUp(self):
        self.tenant, self.user, self.location, self.customer, self.staff, self.policy, self.service, self.hold = _setup()

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_owner_can_create_intent_for_fixed_deposit(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_123", "cs_123")
        mock_get_provider.return_value = fake

        self.policy.deposit_type = BookingPolicy.DepositType.FIXED
        self.policy.deposit_value = Decimal("25.00")
        self.policy.save()
        self.hold.service.price = Decimal("50.00")
        self.hold.service.save()

        result = create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)

        self.assertIsInstance(result, PaymentIntentResult)
        self.assertIsNotNone(result.provider_payment_id)
        paid = Payment.objects.get(pk=result.payment_id)
        self.assertEqual(paid.amount, Decimal("25.00"))
        self.assertEqual(paid.payment_purpose, Payment.Purpose.DEPOSIT)
        self.assertEqual(paid.status, Payment.Status.PROCESSING)
        self.assertEqual(paid.tenant, self.tenant)
        self.hold.refresh_from_db()
        self.assertEqual(self.hold.payment_id, paid.pk)

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_percentages_amount_is_rounded_half_up_and_capped(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_456", "cs_456")
        mock_get_provider.return_value = fake

        self.policy.deposit_type = BookingPolicy.DepositType.PERCENTAGE
        self.policy.deposit_value = Decimal("33.00")
        self.policy.save()
        service_price = Decimal("99.00")
        self.hold.service.price = service_price
        self.hold.service.save()

        result = create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)

        paid = Payment.objects.get(pk=result.payment_id)
        expected = (service_price * Decimal(33) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        self.assertEqual(paid.amount, min(expected, service_price))

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_full_deposit_type(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_789", "cs_789")
        mock_get_provider.return_value = fake

        self.policy.deposit_type = BookingPolicy.DepositType.FULL
        self.policy.save()

        result = create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)

        paid = Payment.objects.get(pk=result.payment_id)
        self.assertEqual(paid.amount, Decimal("100.00"))
        self.assertEqual(paid.payment_purpose, Payment.Purpose.FULL_PAYMENT)

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_service_level_policy_overrides_tenant_default(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_svc", "cs_svc")
        mock_get_provider.return_value = fake

        svc_policy = BookingPolicy.objects.create(
            tenant=self.tenant, name="Service Policy", deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("40.00"), is_default=False
        )
        self.hold.service.booking_policy_id = svc_policy.pk
        self.hold.service.save()

        result = create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)
        paid = Payment.objects.get(pk=result.payment_id)
        self.assertEqual(paid.amount, Decimal("40.00"))

    def test_none_deposit_returns_error_no_payment(self):
        self.policy.deposit_type = BookingPolicy.DepositType.NONE
        self.policy.save()
        with self.assertRaises(BookingValidationError) as ctx:
            create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)
        self.assertIn("No payment", str(ctx.exception))
        self.assertEqual(Payment.objects.count(), 0)

    def test_missing_policy_returns_error_no_payment(self):
        self.policy.is_default = False
        self.policy.save()
        # Delete all booking policies for this tenant
        BookingPolicy.objects.filter(tenant=self.tenant).delete()

        with self.assertRaises(BookingValidationError) as ctx:
            create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)
        self.assertIn("effective booking policy", str(ctx.exception))
        self.assertEqual(Payment.objects.count(), 0)

    def test_expired_hold_raises_state_error_and_creates_no_payment(self):
        now = datetime.now(tz=UTC)
        expires_at = now - timedelta(hours=1)
        BookingHold.objects.filter(pk=self.hold.pk).update(status=BookingHold.Status.EXPIRED, expires_at=expires_at)
        with self.assertRaises(BookingStateError) as ctx:
            create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)
        self.assertIn("Expired", str(ctx.exception))
        self.assertEqual(Payment.objects.count(), 0)

    def test_released_hold_raises_state_error_and_creates_no_payment(self):
        BookingHold.objects.filter(pk=self.hold.pk).update(status=BookingHold.Status.RELEASED)
        with self.assertRaises(BookingStateError) as ctx:
            create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)
        self.assertIn("ACTIVE holds", str(ctx.exception))

    def test_cross_tenant_hold_returns_404_and_creates_no_payment(self):
        other_tenant = Tenant.objects.create(name="OtherOth", slug="otheroth-tenant", legal_name="Oth LLC")

        with self.assertRaises(BookingNotFoundError) as ctx:
            create_booking_hold_payment_intent(tenant=other_tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)
        self.assertIn("not found", str(ctx.exception))
        self.assertEqual(Payment.objects.count(), 0)

    def test_existing_linked_processing_payment_returns_no_duplicate(self):
        paid = Payment.objects.create(
            tenant=self.tenant, customer=self.customer,
            context_type=Payment.ContextType.BOOKING, context_id=self.hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT, provider=Payment.Provider.STRIPE,
            amount=Decimal("50.00"), currency="USD", status=Payment.Status.PROCESSING,
        )
        self.hold.payment = paid
        self.hold.save()

        result = create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE)

        self.assertEqual(result.payment_id, paid.pk)
        self.assertFalse(result.created)
        self.assertEqual(Payment.objects.count(), 1)

    def test_default_stripe_raises_config_error_and_creates_no_payment(self):
        self.policy.deposit_type = BookingPolicy.DepositType.FIXED
        self.policy.deposit_value = Decimal("20.00")
        self.policy.save()

        with self.assertRaises(PaymentProviderConfigurationError):
            create_booking_hold_payment_intent(tenant=self.tenant, hold_id=self.hold.pk)
        self.assertEqual(Payment.objects.count(), 0)
        self.hold.refresh_from_db()
        self.assertIsNone(self.hold.payment_id)

    def test_active_hold_past_expiry_is_marked_expired_without_payment(self):
        now = datetime.now(tz=UTC)
        self.policy.deposit_type = BookingPolicy.DepositType.FIXED
        self.policy.deposit_value = Decimal("20.00")
        self.policy.save()
        BookingHold.objects.filter(pk=self.hold.pk).update(
            status=BookingHold.Status.ACTIVE,
            expires_at=now - timedelta(minutes=1),
        )

        with self.assertRaises(BookingStateError) as ctx:
            create_booking_hold_payment_intent(
                tenant=self.tenant,
                hold_id=self.hold.pk,
                provider=Payment.Provider.STRIPE,
                now=now,
            )
        self.assertIn("Expired", str(ctx.exception))
        self.hold.refresh_from_db()
        self.assertEqual(self.hold.status, BookingHold.Status.EXPIRED)
        self.assertEqual(Payment.objects.count(), 0)


# -- Provider idempotency protocol tests ---------------------------------------

class ProviderIdempotencyProtocolTest(TestCase):
    """Test 1: A mocked provider receives the stable key
    ``barberos:payment:<persisted id>`` and exact server-owned metadata."""

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Hold Shop", slug="hold-shop-idem", legal_name="Hold Shop LLC")
        location = Location.objects.create(tenant=self.tenant, name="Main")
        customer = Customer.objects.create(tenant=self.tenant, first_name="Sam")
        staff = StaffMember.objects.create(tenant=self.tenant, display_name="Test", is_bookable=True)
        StaffLocation.objects.create(staff_member=staff, location=location)
        self.policy = BookingPolicy.objects.create(
            tenant=self.tenant, name="Default", deposit_type=BookingPolicy.DepositType.NONE, is_default=True
        )
        cat = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        self.service = Service.objects.create(
            tenant=self.tenant, category=cat, name="Cut", price=Decimal("100.00"), duration_minutes=60
        )
        now = datetime.now(tz=UTC)
        self.hold = BookingHold.objects.create(
            tenant=self.tenant, location=location, customer=customer, staff_member=staff, service=self.service,
            start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_mocked_provider_receives_stable_key_and_exact_metadata(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_stable", "cs_stable")
        mock_get_provider.return_value = fake

        self.policy.deposit_type = BookingPolicy.DepositType.FIXED
        self.policy.deposit_value = Decimal("20.00")
        self.policy.save()

        result = create_booking_hold_payment_intent(
            tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE,
        )

        paid = Payment.objects.get(pk=result.payment_id)
        expected_key = f"barberos:payment:{paid.pk}"

        # Verify the call arguments received by the mock.
        call_kwargs = fake.create_intent.call_args[1]
        self.assertEqual(call_kwargs["idempotency_key"], expected_key)
        self.assertIsInstance(call_kwargs["metadata"], dict)
        meta = call_kwargs["metadata"]
        self.assertEqual(meta["tenant_id"], str(self.tenant.pk))
        self.assertEqual(meta["payment_id"], str(paid.pk))
        self.assertEqual(meta["booking_hold_id"], str(self.hold.pk))
        # customer_id is stringified; may be "" if nullable.
        self.assertIsInstance(meta["customer_id"], str)

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_repeated_key_derivation_is_identical(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_dup", "cs_dup")
        mock_get_provider.return_value = fake

        self.policy.deposit_type = BookingPolicy.DepositType.FIXED
        self.policy.deposit_value = Decimal("15.00")
        self.policy.save()

        result_a = create_booking_hold_payment_intent(
            tenant=self.tenant, hold_id=self.hold.pk, provider=Payment.Provider.STRIPE,
        )
        paid = Payment.objects.get(pk=result_a.payment_id)

        # Derive the key a second time from the same persisted payment.
        from apps.payments.domain import _derive_provider_idempotency_key
        expected_key = f"barberos:payment:{paid.pk}"
        actual_key = _derive_provider_idempotency_key(paid.pk)
        self.assertEqual(expected_key, actual_key)
