"""Model tests for the shared Payment layer foundation."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase

from apps.customers.models import Customer
from apps.payments.models import Payment, Refund, WebhookEvent
from apps.tenants.models import Tenant


class PaymentModelTestCase(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop",
            slug="main-shop",
            legal_name="Main Shop LLC",
            currency="USD",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="other-shop",
            legal_name="Other Shop LLC",
            currency="USD",
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Alex",
            email="alex@example.com",
        )
        self.other_customer = Customer.objects.create(
            tenant=self.other_tenant,
            first_name="Other",
            email="other@example.com",
        )
        self.user = get_user_model().objects.create_user(
            email="owner@example.com",
            password="password123",
        )

    def _payment(self, **overrides):
        data = {
            "tenant": self.tenant,
            "customer": self.customer,
            "context_type": Payment.ContextType.BOOKING,
            "context_id": 1,
            "payment_purpose": Payment.Purpose.DEPOSIT,
            "provider": Payment.Provider.STRIPE,
            "provider_payment_id": "pi_123",
            "amount": Decimal("25.00"),
            "currency": "USD",
            "status": Payment.Status.PENDING,
        }
        data.update(overrides)
        return Payment(**data)

    def _saved_payment(self, **overrides):
        payment = self._payment(**overrides)
        payment.full_clean()
        payment.save()
        return payment

    def test_payment_clean_normalizes_currency_and_accepts_valid_data(self):
        payment = self._payment(currency="usd", metadata={"source": "test"})

        payment.full_clean()
        payment.save()

        self.assertEqual(payment.currency, "USD")
        self.assertEqual(payment.metadata, {"source": "test"})
        self.assertEqual(payment.status, Payment.Status.PENDING)

    def test_payment_rejects_cross_tenant_customer(self):
        payment = self._payment(customer=self.other_customer)

        with self.assertRaises(ValidationError) as exc:
            payment.full_clean()

        self.assertIn("customer", exc.exception.message_dict)

    def test_payment_rejects_invalid_amount_currency_and_context_id(self):
        payment = self._payment(
            amount=Decimal("-1.00"),
            currency="US12",
            context_id=0,
        )

        with self.assertRaises(ValidationError) as exc:
            payment.full_clean()

        self.assertIn("amount", exc.exception.message_dict)
        self.assertIn("currency", exc.exception.message_dict)
        self.assertIn("context_id", exc.exception.message_dict)

    def test_provider_payment_id_is_unique_per_provider_when_present(self):
        self._saved_payment(provider_payment_id="pi_duplicate")

        duplicate = self._payment(provider_payment_id="pi_duplicate")
        with self.assertRaises(IntegrityError):
            duplicate.save()

    def test_blank_provider_payment_id_can_repeat_for_manual_payments(self):
        self._saved_payment(
            provider=Payment.Provider.CASH,
            provider_payment_id="",
            context_id=11,
        )
        second = self._payment(
            provider=Payment.Provider.CASH,
            provider_payment_id="",
            context_id=12,
        )

        second.full_clean()
        second.save()

        self.assertEqual(
            Payment.objects.filter(
                provider=Payment.Provider.CASH,
                provider_payment_id="",
            ).count(),
            2,
        )

    def test_refund_clean_validates_tenant_currency_and_total_amount(self):
        payment = self._saved_payment(amount=Decimal("100.00"))
        first = Refund(
            tenant=self.tenant,
            payment=payment,
            amount=Decimal("60.00"),
            currency="usd",
            status=Refund.Status.SUCCEEDED,
            reason="Partial refund",
            created_by_user=self.user,
        )
        first.full_clean()
        first.save()
        self.assertEqual(first.currency, "USD")

        over_refund = Refund(
            tenant=self.tenant,
            payment=payment,
            amount=Decimal("41.00"),
            currency="USD",
            status=Refund.Status.PENDING,
        )
        with self.assertRaises(ValidationError) as exc:
            over_refund.full_clean()
        self.assertIn("amount", exc.exception.message_dict)

        cross_tenant = Refund(
            tenant=self.other_tenant,
            payment=payment,
            amount=Decimal("1.00"),
            currency="USD",
        )
        with self.assertRaises(ValidationError) as exc:
            cross_tenant.full_clean()
        self.assertIn("payment", exc.exception.message_dict)

        wrong_currency = Refund(
            tenant=self.tenant,
            payment=payment,
            amount=Decimal("1.00"),
            currency="EUR",
        )
        with self.assertRaises(ValidationError) as exc:
            wrong_currency.full_clean()
        self.assertIn("currency", exc.exception.message_dict)

    def test_failed_or_cancelled_refunds_do_not_count_against_refund_total(self):
        payment = self._saved_payment(amount=Decimal("100.00"))
        Refund.objects.create(
            tenant=self.tenant,
            payment=payment,
            amount=Decimal("100.00"),
            currency="USD",
            status=Refund.Status.FAILED,
        )
        Refund.objects.create(
            tenant=self.tenant,
            payment=payment,
            amount=Decimal("100.00"),
            currency="USD",
            status=Refund.Status.CANCELLED,
        )
        valid_refund = Refund(
            tenant=self.tenant,
            payment=payment,
            amount=Decimal("100.00"),
            currency="USD",
            status=Refund.Status.PENDING,
        )

        valid_refund.full_clean()
        valid_refund.save()

        self.assertEqual(
            Refund.objects.filter(payment=payment, status=Refund.Status.PENDING).count(),
            1,
        )

    def test_provider_refund_id_is_unique_when_present(self):
        payment = self._saved_payment(amount=Decimal("100.00"))
        Refund.objects.create(
            tenant=self.tenant,
            payment=payment,
            provider_refund_id="re_duplicate",
            amount=Decimal("10.00"),
            currency="USD",
        )

        with self.assertRaises(IntegrityError):
            Refund.objects.create(
                tenant=self.tenant,
                payment=payment,
                provider_refund_id="re_duplicate",
                amount=Decimal("10.00"),
                currency="USD",
            )

    def test_webhook_event_provider_event_id_is_globally_unique(self):
        WebhookEvent.objects.create(
            provider=Payment.Provider.STRIPE,
            provider_event_id="evt_123",
            event_type="payment_intent.succeeded",
            payload={"id": "evt_123"},
        )

        with self.assertRaises(IntegrityError):
            WebhookEvent.objects.create(
                provider=Payment.Provider.STRIPE,
                provider_event_id="evt_123",
                event_type="payment_intent.succeeded",
                payload={"id": "evt_123"},
            )

    def test_webhook_event_defaults_to_received(self):
        event = WebhookEvent.objects.create(
            provider=Payment.Provider.STRIPE,
            provider_event_id="evt_defaults",
            event_type="payment_intent.created",
        )

        self.assertEqual(event.status, WebhookEvent.Status.RECEIVED)
        self.assertEqual(event.payload, {})
        self.assertEqual(event.error_message, "")
