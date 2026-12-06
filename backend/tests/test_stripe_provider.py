"""Unit tests for ``StripePaymentIntentProvider`` adapter."""

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from apps.payments.domain import PaymentProviderConfigurationError
from apps.payments.stripe_provider import (
    StripeCurrencyValidationError,
    StripePaymentIntentProvider,
)


class MissingSecretKeyTest(TestCase):
    """Test 1: Empty / missing secret raises ``PaymentProviderConfigurationError`` and does not call Stripe."""

    def test_missing_secret_raises_configuration_error(self):
        for secret in ("", None):
            with self.subTest(secret=secret), self.settings(STRIPE_SECRET_KEY=secret):
                with self.assertRaises(PaymentProviderConfigurationError) as ctx:
                    StripePaymentIntentProvider()
                self.assertIn("missing or empty", str(ctx.exception))


class ProviderCreateIntentTest(TestCase):
    """Test 2: With an override test secret and mocked ``stripe.PaymentIntent.create``, assert exact
    AUD minor-unit amount, lowercase currency, stable key, server-owned metadata, per-call api_key,
    and returned ID / client secret."""

    @override_settings(STRIPE_SECRET_KEY="sk_test_000")
    @patch("stripe.PaymentIntent.create")
    def test_create_intent_calls_stripe_with_exact_params(self, mock_create):
        # Arrange: mock the return value of stripe.PaymentIntent.create.
        mock_intent = MagicMock()
        mock_intent.get.side_effect = lambda key, default=None: {
            "id": "pi_mocked_001",
            "client_secret": "cs_mocked_001",
        }.get(key, default)
        mock_create.return_value = mock_intent

        provider = StripePaymentIntentProvider()

        # Act.
        result = provider.create_intent(
            amount=Decimal("25.50"),
            currency="AUD",
            purpose="deposit",
            hold_id=42,
            idempotency_key="barberos:payment:7",
            metadata={"tenant_id": "1", "payment_id": "7", "booking_hold_id": "42", "customer_id": ""},
        )

        # Assert returned values.
        self.assertEqual(result, ("pi_mocked_001", "cs_mocked_001"))

        # Assert stripe.PaymentIntent.create was called exactly once with the right keyword arguments.
        mock_create.assert_called_once()
        call_kwargs = mock_create.call_args[1]

        self.assertEqual(call_kwargs["amount"], 2550)
        self.assertEqual(call_kwargs["currency"], "aud")
        self.assertEqual(call_kwargs["idempotency_key"], "barberos:payment:7")
        self.assertEqual(call_kwargs["metadata"]["tenant_id"], "1")
        self.assertEqual(call_kwargs["metadata"]["payment_id"], "7")
        self.assertEqual(call_kwargs["metadata"]["booking_hold_id"], "42")
        self.assertEqual(call_kwargs["metadata"]["customer_id"], "")
        self.assertEqual(call_kwargs["api_key"], provider._secret_key)


class UnsupportedCurrencyTest(TestCase):
    """Test 3: Unsupported currency fails before ``stripe.PaymentIntent.create`` is called."""

    @override_settings(STRIPE_SECRET_KEY="sk_test_000")
    @patch("stripe.PaymentIntent.create")
    def test_unsupported_currency_fails_before_stripe_call(self, mock_create):
        provider = StripePaymentIntentProvider()

        with self.assertRaises(StripeCurrencyValidationError):
            provider.create_intent(
                amount=Decimal("10.00"),
                currency="JPY",
                purpose="deposit",
                hold_id=99,
                idempotency_key="idem-x",
                metadata={},
            )

        # Stripe must never have been called.
        mock_create.assert_not_called()
