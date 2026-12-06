"""Focused tests for create_customer_booking_hold_payment_intent domain function.

Exactly three tests:
1. A quoted owned hold creates an intent using frozen quote values even after
   mutable Service/BookingPolicy values are changed.
2. A legacy/unquoted hold raises the quote-unavailable domain error and creates
   no Payment.
3. Same-key retry returns the same payment; reusing that key for a different
   hold raises a conflict.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from apps.bookings.domain import (
    BookingStateError,
    BookingValidationError,
)
from apps.bookings.models import BookingHold, BookingPolicy
from apps.customers.models import Customer
from apps.payments.domain import (
    BookingHoldQuoteUnavailableError,
    PaymentIntentResult,
    PaymentProviderConfigurationError,
    PaymentProviderRetryableError,
    create_customer_booking_hold_payment_intent,
)
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant

# -- helpers -------------------------------------------------------------------

def _setup_with_quoted_hold(*, suffix=""):
    """Create tenant + customer + quoted hold (due_now > 0)."""
    tenant = Tenant.objects.create(
        name=f"Quote Shop{suffix}",
        slug=f"quote-shop{suffix}",
        legal_name=f"Quote LLC{suffix}",
    )
    location = Location.objects.create(tenant=tenant, name="Main")
    customer = Customer.objects.create(tenant=tenant, first_name="Quoted")
    staff = StaffMember.objects.create(tenant=tenant, display_name="Svc", is_bookable=True)
    StaffLocation.objects.create(staff_member=staff, location=location)
    cat = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
    service = Service.objects.create(
        tenant=tenant, category=cat, name="Cut", price=Decimal("100.00"), duration_minutes=60
    )
    policy = BookingPolicy.objects.create(
        tenant=tenant, name="Default", deposit_type=BookingPolicy.DepositType.FIXED,
        deposit_value=Decimal("30.00"), is_default=True,
    )
    now = datetime.now(tz=UTC)
    hold = BookingHold.objects.create(
        tenant=tenant, location=location, customer=customer, staff_member=staff, service=service,
        start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
        expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
    )
    # Populate complete frozen quote on the hold.
    hold.service_name_snapshot = "Cut"
    hold.service_price_snapshot = Decimal("100.00")
    hold.duration_minutes_snapshot = 60
    hold.currency = "USD"
    hold.subtotal_amount = Decimal("100.00")
    hold.due_now_amount = Decimal("30.00")
    hold.remaining_amount = Decimal("70.00")
    hold.booking_policy_snapshot = {"deposit_type": "FIXED", "deposit_value": "30.00"}
    hold.buffer_before_minutes_snapshot = 5
    hold.buffer_after_minutes_snapshot = 5
    hold.save(update_fields=[
        "service_name_snapshot", "service_price_snapshot", "duration_minutes_snapshot",
        "buffer_before_minutes_snapshot", "buffer_after_minutes_snapshot",
        "currency", "subtotal_amount", "due_now_amount", "remaining_amount",
        "booking_policy_snapshot",
    ])
    return tenant, location, customer, staff, service, policy, hold


# -- Test 1: quoted hold uses frozen values -----------------------------------

class QuotedHoldCreatesIntentFromFrozenQuoteTest(TestCase):
    """Test 1: A quoted owned hold creates an intent using frozen quote values
    even after mutable Service/BookingPolicy values are changed."""

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_frozen_quote_values_used_not_mutable_models(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = (None, None)
        mock_get_provider.return_value = fake

        tenant, _location, customer, _staff, service, policy, hold = _setup_with_quoted_hold()

        # Mutate the live models after the quote is captured.
        service.price = Decimal("999.00")
        service.save()
        policy.deposit_type = BookingPolicy.DepositType.FIXED
        policy.deposit_value = Decimal("999.00")
        policy.save()

        result = create_customer_booking_hold_payment_intent(
            tenant=tenant, customer=customer, hold_id=hold.pk,
            idempotency_key="intent-key-1", provider=Payment.Provider.STRIPE,
        )

        self.assertIsInstance(result, PaymentIntentResult)
        paid = Payment.objects.get(pk=result.payment_id)
        # Must use the *frozen* due_now_amount from the hold snapshot (30.00), not 999.
        self.assertEqual(paid.amount, Decimal("30.00"))
        self.assertEqual(paid.currency, "USD")
        self.assertEqual(paid.payment_purpose, Payment.Purpose.DEPOSIT)
        self.assertEqual(paid.idempotency_key, "intent-key-1")


# -- Test 2: legacy/unquoted hold raises quote-unavailable --------------------

class LegacyUnquotedHoldTest(TestCase):
    """Test 2: A legacy/unquoted hold raises the quote-unavailable domain error
    and creates no Payment."""

    def test_legacy_hold_raises_quote_unavailable(self):
        tenant = Tenant.objects.create(name="Legacy Shop", slug="legacy-shop-2", legal_name="Legacy LLC")
        location = Location.objects.create(tenant=tenant, name="Main")
        customer = Customer.objects.create(tenant=tenant, first_name="Legacy")
        staff = StaffMember.objects.create(tenant=tenant, display_name="S", is_bookable=True)
        StaffLocation.objects.create(staff_member=staff, location=location)
        cat = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
        service = Service.objects.create(tenant=tenant, category=cat, name="Cut", price=Decimal("50.00"), duration_minutes=30)
        now = datetime.now(tz=UTC)
        hold = BookingHold.objects.create(
            tenant=tenant, location=location, customer=customer, staff_member=staff, service=service,
            start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )
        # hold has no quote snapshots — all NULL (legacy)

        with self.assertRaises(BookingHoldQuoteUnavailableError) as ctx:
            create_customer_booking_hold_payment_intent(
                tenant=tenant, customer=customer, hold_id=hold.pk,
                idempotency_key="intent-key-2", provider=Payment.Provider.STRIPE,
            )
        self.assertIn("complete frozen quote", str(ctx.exception))
        self.assertEqual(Payment.objects.count(), 0)


# -- Test 3: idempotency key behaviour (same-key retry, different-key on same
#    linked hold, cross-hold key collision) -----------------------------------

class IdempotencyKeyRetryTest(TestCase):
    """Test 3: Same-key retry returns the same payment; reusing that key for a
    different hold raises a conflict.

    Subtests:
      - same-key retry returns existing payment with created=False;
      - different key for the same already-linked hold raises domain state/conflict error;
      - reusing the same key for a different hold raises a key-collision error.
    """

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Retry Shop", slug="retry-shop", legal_name="Retry LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="Retry")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="R", is_bookable=True)
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        cat = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        self.service = Service.objects.create(tenant=self.tenant, category=cat, name="Cut", price=Decimal("50.00"), duration_minutes=30)
        _policy = BookingPolicy.objects.create(
            tenant=self.tenant, name="Default", deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("10.00"), is_default=True,
        )
        now = datetime.now(tz=UTC)
        # Two separate holds for the same customer.
        self.hold_a = BookingHold.objects.create(
            tenant=self.tenant, location=self.location, customer=self.customer, staff_member=self.staff, service=self.service,
            start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )
        self.hold_a.service_name_snapshot = "Cut"
        self.hold_a.service_price_snapshot = Decimal("50.00")
        self.hold_a.duration_minutes_snapshot = 30
        self.hold_a.currency = "USD"
        self.hold_a.subtotal_amount = Decimal("50.00")
        self.hold_a.due_now_amount = Decimal("10.00")
        self.hold_a.remaining_amount = Decimal("40.00")
        self.hold_a.booking_policy_snapshot = {"deposit_type": "FIXED", "deposit_value": "10.00"}
        self.hold_a.buffer_before_minutes_snapshot = 5
        self.hold_a.buffer_after_minutes_snapshot = 5
        self.hold_a.save(update_fields=[
            "service_name_snapshot", "service_price_snapshot", "duration_minutes_snapshot",
            "buffer_before_minutes_snapshot", "buffer_after_minutes_snapshot",
            "currency", "subtotal_amount", "due_now_amount", "remaining_amount",
            "booking_policy_snapshot",
        ])

        self.hold_b = BookingHold.objects.create(
            tenant=self.tenant, location=self.location, customer=self.customer, staff_member=self.staff, service=self.service,
            start_at=now + timedelta(hours=4), end_at=now + timedelta(hours=5),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )
        self.hold_b.service_name_snapshot = "Cut"
        self.hold_b.service_price_snapshot = Decimal("50.00")
        self.hold_b.duration_minutes_snapshot = 30
        self.hold_b.currency = "USD"
        self.hold_b.subtotal_amount = Decimal("50.00")
        self.hold_b.due_now_amount = Decimal("10.00")
        self.hold_b.remaining_amount = Decimal("40.00")
        self.hold_b.booking_policy_snapshot = {"deposit_type": "FIXED", "deposit_value": "10.00"}
        self.hold_b.buffer_before_minutes_snapshot = 5
        self.hold_b.buffer_after_minutes_snapshot = 5
        self.hold_b.save(update_fields=[
            "service_name_snapshot", "service_price_snapshot", "duration_minutes_snapshot",
            "buffer_before_minutes_snapshot", "buffer_after_minutes_snapshot",
            "currency", "subtotal_amount", "due_now_amount", "remaining_amount",
            "booking_policy_snapshot",
        ])

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_idempotency_key_behaviour(self, mock_get_provider):
        fake = MagicMock()
        fake.create_intent.return_value = (None, None)
        mock_get_provider.return_value = fake

        # -- subtest 1: same-key retry returns existing payment -----------------
        result_a = create_customer_booking_hold_payment_intent(
            tenant=self.tenant, customer=self.customer, hold_id=self.hold_a.pk,
            idempotency_key="same-key", provider=Payment.Provider.STRIPE,
        )
        self.assertTrue(result_a.created)

        result_b = create_customer_booking_hold_payment_intent(
            tenant=self.tenant, customer=self.customer, hold_id=self.hold_a.pk,
            idempotency_key="same-key", provider=Payment.Provider.STRIPE,
        )
        self.assertEqual(result_a.payment_id, result_b.payment_id)
        self.assertFalse(result_b.created)
        self.assertEqual(Payment.objects.count(), 1)

        # -- subtest 2: different key for same linked hold raises conflict ------
        with self.assertRaises(BookingStateError) as ctx:
            create_customer_booking_hold_payment_intent(
                tenant=self.tenant, customer=self.customer, hold_id=self.hold_a.pk,
                idempotency_key="different-key", provider=Payment.Provider.STRIPE,
            )
        self.assertIn("already has a linked payment", str(ctx.exception))
        self.assertEqual(Payment.objects.count(), 1)

        # -- subtest 3: same key on terminal FAILED rejects without provider --
        old_payment = Payment.objects.get(pk=result_a.payment_id)
        Payment.objects.filter(pk=old_payment.pk).update(status=Payment.Status.FAILED)
        provider_calls_before_failed_retry = fake.create_intent.call_count
        with self.assertRaises(BookingStateError) as ctx:
            create_customer_booking_hold_payment_intent(
                tenant=self.tenant, customer=self.customer, hold_id=self.hold_a.pk,
                idempotency_key="same-key", provider=Payment.Provider.STRIPE,
            )
        self.assertIn("has failed", str(ctx.exception))
        self.assertEqual(fake.create_intent.call_count, provider_calls_before_failed_retry)
        self.assertEqual(Payment.objects.count(), 1)

        # -- subtest 4: fresh key replaces FAILED payment and preserves audit --
        replacement = create_customer_booking_hold_payment_intent(
            tenant=self.tenant, customer=self.customer, hold_id=self.hold_a.pk,
            idempotency_key="replacement-key", provider=Payment.Provider.STRIPE,
        )
        self.assertTrue(replacement.created)
        self.assertNotEqual(replacement.payment_id, old_payment.pk)
        self.assertEqual(Payment.objects.count(), 2)
        old_payment.refresh_from_db()
        replacement_payment = Payment.objects.get(pk=replacement.payment_id)
        self.hold_a.refresh_from_db()
        self.assertEqual(old_payment.status, Payment.Status.FAILED)
        self.assertEqual(old_payment.idempotency_key, "same-key")
        self.assertEqual(self.hold_a.payment_id, replacement_payment.pk)
        self.assertEqual(replacement_payment.idempotency_key, "replacement-key")
        self.assertEqual(replacement_payment.amount, Decimal("10.00"))
        self.assertEqual(replacement_payment.currency, "USD")
        self.assertEqual(replacement_payment.payment_purpose, Payment.Purpose.DEPOSIT)
        self.assertEqual(
            fake.create_intent.call_args_list[-1].kwargs["idempotency_key"],
            f"barberos:payment:{replacement_payment.pk}",
        )

        # -- subtest 5: terminal key reuse for another hold remains a conflict -
        with self.assertRaises(BookingValidationError) as ctx:
            create_customer_booking_hold_payment_intent(
                tenant=self.tenant, customer=self.customer, hold_id=self.hold_b.pk,
                idempotency_key="same-key", provider=Payment.Provider.STRIPE,
            )
        self.assertIn("already in use for a different hold", str(ctx.exception))


# -- Test 4: retry provider binding for PENDING customer intent ----------------

class RetryProviderBindingForPendingIntentTest(TestCase):
    """Test 4: Retryable provider failure leaves a single PENDING linked payment;
    retry with same client key calls provider using the same stable provider key
    and binds provider ID/client secret as PROCESSING.

    Subtests:
      - initial call fails with retryable error → Payment stays PENDING, hold.linked;
      - second call with same key calls provider again using same stable provider key
        and succeeds → Payment transitions to PROCESSING with bindings;
      - third call with same key returns existing PROCESSING without another provider call.
    """

    def setUp(self):
        (
            self.tenant,
            self.location,
            self.customer,
            self.staff,
            self.service,
            self.policy,
            self.hold,
        ) = _setup_with_quoted_hold()

    def test_retryable_failure_then_success(self):
        """Retryable provider failure leaves a single PENDING linked payment;
        retry with same client key calls provider using the same stable
        provider key and binds provider ID/client secret as PROCESSING.

        Subtests:
          - initial call fails with retryable error → Payment stays PENDING, hold.linked;
          - second call with same key calls provider again using same stable provider key
            and succeeds → Payment transitions to PROCESSING with bindings;
          - third call with same key returns existing PROCESSING without another provider call.
        """
        keys_used = []

        def side_effect(**kw):
            keys_used.append(kw.get("idempotency_key"))
            if len(keys_used) == 1:
                raise PaymentProviderRetryableError("Temporary provider failure")
            return ("pi_retried", "cs_retried")

        with patch("apps.payments.domain.get_payment_intent_provider") as mock_get:
            fake = MagicMock()
            fake.create_intent.side_effect = side_effect
            mock_get.return_value = fake

            # -- subtest 1: first call fails, leaves PENDING ------------------
            with self.assertRaises(PaymentProviderRetryableError):
                create_customer_booking_hold_payment_intent(
                    tenant=self.tenant,
                    customer=self.customer,
                    hold_id=self.hold.pk,
                    idempotency_key="retry-key",
                    provider=Payment.Provider.STRIPE,
                )

            paid = Payment.objects.get()
            self.assertEqual(paid.status, Payment.Status.PENDING)
            self.assertIsNone(paid.provider_payment_id)
            self.assertIsNone(paid.provider_client_secret)
            self.hold.refresh_from_db()
            self.assertEqual(self.hold.payment_id, paid.pk)

            # -- subtest 1b: corrupt hold quote to all-NULL legacy snapshot ---
            BookingHold.objects.filter(pk=self.hold.pk).update(
                service_name_snapshot=None,
                service_price_snapshot=None,
                duration_minutes_snapshot=None,
                buffer_before_minutes_snapshot=None,
                buffer_after_minutes_snapshot=None,
                currency=None,
                subtotal_amount=None,
                due_now_amount=None,
                remaining_amount=None,
                booking_policy_snapshot=None,
            )

            # -- subtest 2: second call with same key retries and succeeds ----
            result = create_customer_booking_hold_payment_intent(
                tenant=self.tenant,
                customer=self.customer,
                hold_id=self.hold.pk,
                idempotency_key="retry-key",
                provider=Payment.Provider.STRIPE,
            )

            self.assertFalse(result.created)
            paid.refresh_from_db()
            self.assertEqual(paid.status, Payment.Status.PROCESSING)
            self.assertEqual(paid.provider_payment_id, "pi_retried")
            self.assertEqual(paid.provider_client_secret, "cs_retried")

        # -- subtest 3: third call with same key returns without provider call
        with patch("apps.payments.domain.get_payment_intent_provider") as mock_get:
            fake = MagicMock()
            mock_get.return_value = fake

            result2 = create_customer_booking_hold_payment_intent(
                tenant=self.tenant,
                customer=self.customer,
                hold_id=self.hold.pk,
                idempotency_key="retry-key",
                provider=Payment.Provider.STRIPE,
            )
            self.assertFalse(result2.created)
            fake.create_intent.assert_not_called()

        # -- subtest 5: missing provider configuration creates no payment ----
        (
            tenant,
            _location,
            customer,
            _staff,
            _service,
            _policy,
            fresh_hold,
        ) = _setup_with_quoted_hold(suffix="-configuration")
        payment_count = Payment.objects.count()
        with patch(
            "apps.payments.domain.get_payment_intent_provider",
            side_effect=PaymentProviderConfigurationError("Stripe is unavailable."),
        ), self.assertRaises(PaymentProviderConfigurationError):
            create_customer_booking_hold_payment_intent(
                tenant=tenant,
                customer=customer,
                hold_id=fresh_hold.pk,
                idempotency_key="configuration-key",
                provider=Payment.Provider.STRIPE,
            )
        fresh_hold.refresh_from_db()
        self.assertIsNone(fresh_hold.payment_id)
        self.assertEqual(Payment.objects.count(), payment_count)

        # -- subtest 4: verify same stable provider key used on both calls --
        expected_key = f"barberos:payment:{paid.pk}"
        self.assertEqual(len(keys_used), 2)
        self.assertEqual(keys_used[0], expected_key)
        self.assertEqual(keys_used[1], expected_key)


# -- Test 5: PROCESSING returns without provider call; different key rejected ---

class ProcessingAndConflictSubtest(TestCase):
    """Test 5: Use subtests to verify:
      - same key on existing PROCESSING returns without provider call;
      - different key on PENDING/PROCESSING is rejected without provider call.
    """

    def setUp(self):
        (
            self.tenant,
            self.location,
            self.customer,
            self.staff,
            self.service,
            self.policy,
            self.hold,
        ) = _setup_with_quoted_hold()

    def test_processing_and_conflict_behaviour(self):
        """Subtests: same-key on PROCESSING, different-key on PROCESSING,
        different-key on PENDING."""
        # -- subtest 1: create a bound PROCESSING payment -------------------
        with patch("apps.payments.domain.get_payment_intent_provider") as mock_get:
            fake = MagicMock()
            fake.create_intent.return_value = ("pi_existing", "cs_existing")
            mock_get.return_value = fake

            result = create_customer_booking_hold_payment_intent(
                tenant=self.tenant,
                customer=self.customer,
                hold_id=self.hold.pk,
                idempotency_key="proc-key",
                provider=Payment.Provider.STRIPE,
            )
            self.assertTrue(result.created)

        # -- subtest 2: same key on PROCESSING returns without provider call
        with patch("apps.payments.domain.get_payment_intent_provider") as mock_get:
            fake = MagicMock()
            mock_get.return_value = fake

            result2 = create_customer_booking_hold_payment_intent(
                tenant=self.tenant,
                customer=self.customer,
                hold_id=self.hold.pk,
                idempotency_key="proc-key",
                provider=Payment.Provider.STRIPE,
            )
            self.assertFalse(result2.created)
            self.assertEqual(result.payment_id, result2.payment_id)
            fake.create_intent.assert_not_called()

        # -- subtest 3: different key on PROCESSING is rejected ------------
        with patch("apps.payments.domain.get_payment_intent_provider") as mock_get:
            fake = MagicMock()
            mock_get.return_value = fake

            with self.assertRaises(BookingStateError):
                create_customer_booking_hold_payment_intent(
                    tenant=self.tenant,
                    customer=self.customer,
                    hold_id=self.hold.pk,
                    idempotency_key="diff-key",
                    provider=Payment.Provider.STRIPE,
                )
            fake.create_intent.assert_not_called()
            self.assertEqual(Payment.objects.count(), 1)

        # -- subtest 4: different key on PENDING (absent bindings) rejected
        paid = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=self.hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("10.00"),
            currency="USD",
            status=Payment.Status.PENDING,
            idempotency_key="pending-key",
        )
        self.hold.payment = paid
        self.hold.save(update_fields=["payment"])

        with patch("apps.payments.domain.get_payment_intent_provider") as mock_get:
            fake = MagicMock()
            mock_get.return_value = fake

            with self.assertRaises(BookingStateError):
                create_customer_booking_hold_payment_intent(
                    tenant=self.tenant,
                    customer=self.customer,
                    hold_id=self.hold.pk,
                    idempotency_key="diff-key-2",
                    provider=Payment.Provider.STRIPE,
                )
            fake.create_intent.assert_not_called()
