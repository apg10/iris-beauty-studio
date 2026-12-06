"""Late-payment reconciliation tests.

Covers the full late-payment flow: webhook detection -> reconciliation case
creation -> refund initiation -> customer status exposure.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.bookings.domain import BookingNotFoundError
from apps.bookings.models import Booking, BookingHold
from apps.customers.models import Customer
from apps.payments.domain import (
    PaymentProviderConfigurationError,
    PaymentProviderRejectedError,
    PaymentProviderRetryableError,
    RefundInitiationError,
    create_refund_intent,
)
from apps.payments.models import Payment, ReconciliationCase, RefundIntent, WebhookEvent
from apps.payments.stripe_provider import StripeRefundProvider
from apps.payments.webhook import consume_webhook_event
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


def _create_fixture(*, hold_status: str, payment_status: str, session_id: str = "cs_test_abc123"):
    """Create the tenant-owned objects used by the reconciliation tests."""
    tenant = Tenant.objects.create(
        name="Reconciliation Shop",
        slug="reconciliation-shop",
        legal_name="Reconciliation LLC",
    )
    location = Location.objects.create(tenant=tenant, name="Main")
    customer = Customer.objects.create(tenant=tenant, first_name="Payer")
    staff = StaffMember.objects.create(tenant=tenant, display_name="Barber", is_bookable=True)
    StaffLocation.objects.create(staff_member=staff, location=location)
    service = Service.objects.create(
        tenant=tenant,
        category=ServiceCategory.objects.create(tenant=tenant, name="Cuts"),
        name="Test Cut",
        duration_minutes=30,
        price=Decimal("50.00"),
        currency="USD",
    )

    now = timezone.now()
    hold = BookingHold.objects.create(
        tenant=tenant,
        location=location,
        customer=customer,
        staff_member=staff,
        service=service,
        status=hold_status,
        start_at=now + timedelta(hours=2),
        end_at=now + timedelta(hours=3),
        expires_at=(now - timedelta(minutes=10))
        if hold_status == BookingHold.Status.EXPIRED
        else now + timedelta(minutes=20),
        guest_token_hash=hashlib.sha256(b"reconciliation-token").hexdigest(),
        idempotency_key="reconciliation-hold-key",
        service_name_snapshot="Test Cut",
        service_price_snapshot=Decimal("50.00"),
        duration_minutes_snapshot=30,
        buffer_before_minutes_snapshot=5,
        buffer_after_minutes_snapshot=5,
        currency="USD",
        subtotal_amount=Decimal("50.00"),
        due_now_amount=Decimal("50.00"),
        remaining_amount=Decimal("0.00"),
        booking_policy_snapshot={"deposit_type": "FULL"},
    )
    payment = Payment.objects.create(
        tenant=tenant,
        customer=customer,
        context_type=Payment.ContextType.BOOKING,
        context_id=hold.pk,
        payment_purpose=Payment.Purpose.FULL_PAYMENT,
        provider=Payment.Provider.STRIPE,
        amount=Decimal("50.00"),
        currency="USD",
        status=payment_status,
        provider_payment_id="pi_test_reconciliation",
        provider_checkout_session_id=session_id,
    )
    hold.payment = payment
    hold.save(update_fields=["payment"])
    return tenant, customer, hold, payment


def _checkout_payload(*, event_id: str, session_id: str, payment_status: str = "paid") -> bytes:
    return json.dumps(
        {
            "id": event_id,
            "object": "event",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": session_id,
                    "object": "checkout.session",
                    "payment_status": payment_status,
                }
            },
        },
        separators=(",", ":"),
    ).encode("utf-8")


class LatePaymentReconciliationTest(TestCase):
    """Webhook late-payment reconciliation flow."""

    def _create_expired_hold_with_payment(self):
        return _create_fixture(
            hold_status=BookingHold.Status.EXPIRED,
            payment_status=Payment.Status.PROCESSING,
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch("apps.payments.stripe_provider.StripeRefundProvider.refund_payment", return_value="re_test_late")
    def test_webhook_late_payment_creates_reconciliation_case(self, refund_payment):
        """Paid checkout for an expired hold creates and initiates a refund case."""
        _tenant, _customer, hold, payment = self._create_expired_hold_with_payment()

        event = consume_webhook_event(
            provider_event_id="evt_late_reconciliation",
            event_type="checkout.session.completed",
            raw_payload=_checkout_payload(
                event_id="evt_late_reconciliation",
                session_id=payment.provider_checkout_session_id,
            ),
        )

        case = ReconciliationCase.objects.get(payment=payment)
        refund_intent = RefundIntent.objects.get(reconciliation_case=case)
        self.assertEqual(case.hold_id, hold.pk)
        self.assertEqual(case.status, ReconciliationCase.Status.REFUND_INITIATED)
        self.assertEqual(case.decision, ReconciliationCase.Decision.REFUND)
        self.assertEqual(refund_intent.status, RefundIntent.Status.SUCCEEDED)
        self.assertEqual(refund_intent.amount, payment.amount)
        self.assertEqual(refund_intent.currency, payment.currency)
        self.assertEqual(refund_intent.provider_refund_id, "re_test_late")
        refund_payment.assert_called_once_with(
            payment_intent_id=payment.provider_payment_id,
            amount=5000,
            reason="duplicate",
            idempotency_key=f"refund-{case.pk}-{payment.pk}",
        )
        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertFalse(Booking.objects.filter(tenant=payment.tenant).exists())

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch("apps.payments.stripe_provider.StripeRefundProvider.refund_payment", return_value="re_test_processed")
    def test_webhook_late_payment_marks_event_processed_not_failed(self, _refund_payment):
        """A successful reconciliation is a processed webhook, not a failure."""
        _tenant, _customer, _hold, payment = self._create_expired_hold_with_payment()

        event = consume_webhook_event(
            provider_event_id="evt_late_processed",
            event_type="checkout.session.completed",
            raw_payload=_checkout_payload(
                event_id="evt_late_processed",
                session_id=payment.provider_checkout_session_id,
            ),
        )

        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        self.assertIsNotNone(event.processed_at)
        self.assertIn("Late-payment reconciliation initiated", event.error_message)
        self.assertEqual(
            WebhookEvent.objects.get(provider_event_id=event.provider_event_id).status,
            WebhookEvent.Status.PROCESSED,
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch("apps.payments.stripe_provider.StripeRefundProvider.refund_payment", return_value="re_test_no_booking")
    def test_webhook_late_payment_no_booking_created(self, _refund_payment):
        """An expired hold never becomes a Booking as a result of late payment."""
        tenant, _customer, _hold, payment = self._create_expired_hold_with_payment()

        consume_webhook_event(
            provider_event_id="evt_late_no_booking",
            event_type="checkout.session.completed",
            raw_payload=_checkout_payload(
                event_id="evt_late_no_booking",
                session_id=payment.provider_checkout_session_id,
            ),
        )

        self.assertEqual(Booking.objects.filter(tenant=tenant).count(), 0)
        self.assertEqual(ReconciliationCase.objects.filter(payment=payment).count(), 1)

    @patch(
        "apps.payments.domain.create_refund_intent",
        side_effect=BookingNotFoundError("Booking hold was not found."),
    )
    def test_webhook_late_payment_missing_hold_fails_gracefully(self, _create_refund_intent):
        """A succeeded payment whose hold is missing records a failed webhook."""
        tenant = Tenant.objects.create(name="Missing Hold Shop", slug="missing-hold-shop", legal_name="Missing LLC")
        customer = Customer.objects.create(tenant=tenant, first_name="Missing")
        payment = Payment.objects.create(
            tenant=tenant,
            customer=customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=999999,
            payment_purpose=Payment.Purpose.FULL_PAYMENT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("50.00"),
            currency="USD",
            status=Payment.Status.PROCESSING,
            provider_payment_id="pi_missing_hold",
            provider_checkout_session_id="cs_missing_hold",
        )

        event = consume_webhook_event(
            provider_event_id="evt_missing_hold_reconciliation",
            event_type="checkout.session.completed",
            raw_payload=_checkout_payload(
                event_id="evt_missing_hold_reconciliation",
                session_id=payment.provider_checkout_session_id,
            ),
        )

        payment.refresh_from_db()
        _create_refund_intent.assert_called_once_with(
            payment=payment,
            hold_id=999999,
            reason="Booking confirmation after payment SUCCEEDED failed; "
            f"payment_id={payment.pk}; context_type=BOOKING; context_id=999999; "
            "BookingNotFoundError: Booking hold was not found in the given tenant scope.",
        )
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        self.assertIn("Late-payment reconciliation failed", event.error_message)
        self.assertFalse(ReconciliationCase.objects.filter(payment=payment).exists())


class LatePaymentRefundInitiationTest(TestCase):
    """Domain service: create_refund_intent."""

    def setUp(self):
        _tenant, _customer, self.hold, self.payment = _create_fixture(
            hold_status=BookingHold.Status.EXPIRED,
            payment_status=Payment.Status.SUCCEEDED,
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch("apps.payments.stripe_provider.StripeRefundProvider.refund_payment", return_value="re_test_domain")
    def test_creates_reconciliation_case_and_refund_intent(self, refund_payment):
        case, refund_intent = create_refund_intent(
            payment=self.payment,
            hold_id=self.hold.pk,
            reason="expired before confirmation",
        )

        self.assertEqual(case.payment_id, self.payment.pk)
        self.assertEqual(case.hold_id, self.hold.pk)
        self.assertEqual(case.reason, "expired before confirmation")
        self.assertEqual(case.decision, ReconciliationCase.Decision.REFUND)
        self.assertEqual(case.status, ReconciliationCase.Status.REFUND_INITIATED)
        self.assertEqual(refund_intent.reconciliation_case_id, case.pk)
        self.assertEqual(refund_intent.payment_id, self.payment.pk)
        self.assertEqual(refund_intent.status, RefundIntent.Status.SUCCEEDED)
        refund_payment.assert_called_once_with(
            payment_intent_id=self.payment.provider_payment_id,
            amount=5000,
            reason="duplicate",
            idempotency_key=f"refund-{case.pk}-{self.payment.pk}",
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch("apps.payments.stripe_provider.StripeRefundProvider.refund_payment", return_value="re_test_status")
    def test_updates_case_status_to_refund_initiated(self, _refund_payment):
        case, _refund_intent = create_refund_intent(payment=self.payment, hold_id=self.hold.pk)

        case.refresh_from_db()
        self.assertEqual(case.status, ReconciliationCase.Status.REFUND_INITIATED)

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch(
        "apps.payments.stripe_provider.StripeRefundProvider.refund_payment",
        side_effect=PaymentProviderRejectedError("refund rejected"),
    )
    def test_failure_sets_case_to_refund_failed(self, _refund_payment):
        with self.assertRaises(RefundInitiationError):
            create_refund_intent(payment=self.payment, hold_id=self.hold.pk)

        case = ReconciliationCase.objects.get(payment=self.payment)
        self.assertEqual(case.status, ReconciliationCase.Status.REFUND_FAILED)
        refund_intent = RefundIntent.objects.get(reconciliation_case=case)
        self.assertEqual(refund_intent.status, RefundIntent.Status.FAILED)
        self.assertIn("refund rejected", refund_intent.error_message)


class LatePaymentCustomerStatusTest(TestCase):
    """Customer status view reconciliation exposure."""

    def setUp(self):
        self.client = APIClient()

    def _get_status(self, hold):
        return self.client.get(
            f"/api/customer/shops/{hold.tenant.slug}/bookings/hold/{hold.pk}/status/",
            HTTP_X_BOOKING_CAPABILITY="reconciliation-token",
        )

    def test_reconciliation_exposed_for_expired_hold(self):
        _tenant, _customer, hold, payment = _create_fixture(
            hold_status=BookingHold.Status.EXPIRED,
            payment_status=Payment.Status.SUCCEEDED,
        )
        case = ReconciliationCase.objects.create(
            payment=payment,
            hold=hold,
            status=ReconciliationCase.Status.REFUND_INITIATED,
            decision=ReconciliationCase.Decision.REFUND,
        )

        response = self._get_status(hold)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["reconciliation"],
            {
                "case_id": case.pk,
                "status": ReconciliationCase.Status.REFUND_INITIATED,
                "decision": ReconciliationCase.Decision.REFUND,
            },
        )

    def test_reconciliation_null_when_no_case(self):
        _tenant, _customer, hold, _payment = _create_fixture(
            hold_status=BookingHold.Status.EXPIRED,
            payment_status=Payment.Status.SUCCEEDED,
        )

        response = self._get_status(hold)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["reconciliation"])

    def test_reconciliation_null_when_hold_active(self):
        _tenant, _customer, hold, payment = _create_fixture(
            hold_status=BookingHold.Status.ACTIVE,
            payment_status=Payment.Status.SUCCEEDED,
        )
        ReconciliationCase.objects.create(
            payment=payment,
            hold=hold,
            status=ReconciliationCase.Status.REFUND_INITIATED,
            decision=ReconciliationCase.Decision.REFUND,
        )

        response = self._get_status(hold)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["reconciliation"])


class LatePaymentIdempotencyTest(TestCase):
    """Duplicate webhook event idempotency."""

    @override_settings(STRIPE_SECRET_KEY="sk_test_reconciliation")
    @patch("apps.payments.stripe_provider.StripeRefundProvider.refund_payment", return_value="re_test_idempotent")
    def test_duplicate_event_does_not_create_duplicate_cases(self, refund_payment):
        _tenant, _customer, _hold, payment = _create_fixture(
            hold_status=BookingHold.Status.EXPIRED,
            payment_status=Payment.Status.PROCESSING,
        )
        payload = _checkout_payload(
            event_id="evt_duplicate_late",
            session_id=payment.provider_checkout_session_id,
        )

        first = consume_webhook_event(
            provider_event_id="evt_duplicate_late",
            event_type="checkout.session.completed",
            raw_payload=payload,
        )
        second = consume_webhook_event(
            provider_event_id="evt_duplicate_late",
            event_type="checkout.session.completed",
            raw_payload=payload,
        )

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.status, WebhookEvent.Status.PROCESSED)
        self.assertEqual(
            ReconciliationCase.objects.filter(payment=payment).count(),
            1,
        )
        self.assertEqual(RefundIntent.objects.filter(payment=payment).count(), 1)
        refund_payment.assert_called_once()


class LatePaymentRefundProviderTest(TestCase):
    """StripeRefundProvider behavior."""

    def test_rejects_non_test_keys(self):
        with override_settings(STRIPE_SECRET_KEY="sk_live_not_allowed"), self.assertRaises(
            PaymentProviderConfigurationError
        ):
            StripeRefundProvider()

    @override_settings(STRIPE_SECRET_KEY="sk_test_refund")
    @patch("stripe.Refund.create")
    def test_refund_payment_returns_provider_id(self, refund_create):
        refund_create.return_value = {"id": "re_test_provider"}
        provider = StripeRefundProvider()

        result = provider.refund_payment(
            payment_intent_id="pi_test_provider",
            amount=5000,
            reason="duplicate",
            idempotency_key="refund-case-payment",
        )

        self.assertEqual(result, "re_test_provider")
        refund_create.assert_called_once_with(
            payment_intent="pi_test_provider",
            amount=5000,
            reason="duplicate",
            idempotency_key="refund-case-payment",
            api_key="sk_test_refund",
        )

    @override_settings(STRIPE_SECRET_KEY="sk_test_refund")
    @patch("stripe.Refund.create")
    def test_refund_payment_maps_stripe_error_types(self, refund_create):
        import stripe

        provider = StripeRefundProvider()
        cases = (
            (
                "connection",
                stripe.error.APIConnectionError(message="offline", http_status=500),
                PaymentProviderRetryableError,
            ),
            (
                "api",
                stripe.error.APIError(message="temporary", http_status=500),
                PaymentProviderRetryableError,
            ),
            (
                "rate_limit",
                stripe.error.RateLimitError(message="slow down", http_status=429),
                PaymentProviderRetryableError,
            ),
            (
                "authentication",
                stripe.error.AuthenticationError(message="bad key"),
                PaymentProviderConfigurationError,
            ),
            (
                "invalid_request",
                stripe.error.InvalidRequestError(message="invalid refund", http_status=400, param="amount"),
                PaymentProviderRejectedError,
            ),
            (
                "stripe",
                stripe.error.StripeError(message="provider rejected"),
                PaymentProviderRejectedError,
            ),
        )

        for name, error, expected_error in cases:
            with self.subTest(name=name):
                refund_create.side_effect = error
                with self.assertRaises(expected_error):
                    provider.refund_payment(payment_intent_id="pi_error", amount=5000)
