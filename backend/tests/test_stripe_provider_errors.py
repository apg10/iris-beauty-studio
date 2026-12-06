"""Unit tests for Stripe adapter error classification."""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.payments.domain import (
    PaymentProviderConfigurationError,
    PaymentProviderRejectedError,
    PaymentProviderRetryableError,
)


class RetryableExceptionMappingTest(TestCase):
    """Test 1: Retryable Stripe exceptions map to ``PaymentProviderRetryableError``."""

    @override_settings(STRIPE_SECRET_KEY="sk_test_000")
    @patch("stripe.PaymentIntent.create")
    def test_api_connection_and_rate_limit_errors_become_retryable(self, mock_create):
        import stripe

        provider = __import__("apps.payments.stripe_provider", fromlist=["StripePaymentIntentProvider"]).StripePaymentIntentProvider()

        # APIConnectionError
        mock_create.side_effect = stripe.error.APIConnectionError(
            message="Connection failed", http_status=500
        )
        with self.assertRaises(PaymentProviderRetryableError) as ctx:
            provider.create_intent(
                amount=Decimal("25.50"),
                currency="AUD",
                purpose="deposit",
                hold_id=1,
                idempotency_key="idem-1",
                metadata={},
            )
        self.assertIn("temporarily unavailable", str(ctx.exception))

        # APIError
        mock_create.side_effect = stripe.error.APIError(
            message="Temporary provider failure", http_status=500
        )
        with self.assertRaises(PaymentProviderRetryableError) as ctx:
            provider.create_intent(
                amount=Decimal("10.00"),
                currency="USD",
                purpose="full_payment",
                hold_id=2,
                idempotency_key="idem-api-error",
                metadata={},
            )
        self.assertIn("temporarily unavailable", str(ctx.exception))

        # RateLimitError
        mock_create.side_effect = stripe.error.RateLimitError(
            message="Too many requests", http_status=429
        )
        with self.assertRaises(PaymentProviderRetryableError) as ctx:
            provider.create_intent(
                amount=Decimal("10.00"),
                currency="USD",
                purpose="full_payment",
                hold_id=2,
                idempotency_key="idem-2",
                metadata={},
            )
        self.assertIn("rate-limited", str(ctx.exception))


class AuthenticationAndRejectedExceptionMappingTest(TestCase):
    """Test 2: Authentication, invalid-request, and generic Stripe exceptions map to the correct
    internal configuration/rejected error classes, with sanitized messages."""

    @override_settings(STRIPE_SECRET_KEY="sk_test_000")
    @patch("stripe.PaymentIntent.create")
    def test_deterministic_errors_map_to_sanitized_internal_errors(self, mock_create):
        import stripe

        provider = __import__("apps.payments.stripe_provider", fromlist=["StripePaymentIntentProvider"]).StripePaymentIntentProvider()

        cases = (
            (
                "authentication",
                stripe.error.AuthenticationError(message="Invalid API Key provided: sk_live_12345"),
                PaymentProviderConfigurationError,
                "authentication failed",
                "sk_live",
            ),
            (
                "invalid_request",
                stripe.error.InvalidRequestError(
                    message="No such customer: cus_invalid", http_status=400, param="customer"
                ),
                PaymentProviderRejectedError,
                "invalid",
                "cus_invalid",
            ),
            (
                "generic",
                stripe.error.StripeError(message="Something went wrong on our end"),
                PaymentProviderRejectedError,
                "rejected",
                "Something went wrong",
            ),
        )

        for name, error, error_class, expected_message, forbidden_text in cases:
            with self.subTest(name=name):
                mock_create.side_effect = error
                with self.assertRaises(error_class) as ctx:
                    provider.create_intent(
                        amount=Decimal("5.00"),
                        currency="AUD",
                        purpose="deposit",
                        hold_id=3,
                        idempotency_key=f"idem-{name}",
                        metadata={"customer_id": "cus_invalid"} if name == "invalid_request" else {},
                    )
                self.assertIn(expected_message, str(ctx.exception))
                self.assertNotIn(forbidden_text, str(ctx.exception))
