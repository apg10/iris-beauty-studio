"""Focused tests for Stripe minor-unit conversion boundary (stripe_provider).

Exactly two test methods:
1. AUD/USD valid conversions, using subtests.
2. Invalid inputs, using subtests for unsupported currencies, sub-cent values,
   zero/negative/non-finite/non-Decimal amounts.
"""

from decimal import Decimal

from django.test import TestCase

from apps.payments.stripe_provider import (
    StripeCurrencyValidationError,
    to_stripe_minor_units,
)

# -- Test 1: valid AUD/USD conversions ----------------------------------------

class ValidConversionsTest(TestCase):
    """Test 1: AUD/USD valid conversions using subtests."""

    def test_aud_usd_valid_conversions(self):
        # -- subtest: AUD 25.50 → 2550 ---------------------------
        self.assertEqual(
            to_stripe_minor_units(amount=Decimal("25.50"), currency="AUD"),
            2550,
        )

        # -- subtest: USD 10.00 → 1000 --------------------------
        self.assertEqual(
            to_stripe_minor_units(amount=Decimal("10.00"), currency="usd"),
            1000,
        )

        # -- subtest: case-insensitive currency -------------------
        self.assertEqual(
            to_stripe_minor_units(amount=Decimal("5.00"), currency="aud"),
            500,
        )
        self.assertEqual(
            to_stripe_minor_units(amount=Decimal("1.23"), currency="Usd"),
            123,
        )

        # -- subtest: whole-dollar amounts -----------------------
        self.assertEqual(
            to_stripe_minor_units(amount=Decimal(100), currency="AUD"),
            10000,
        )

        # -- subtest: smallest cent value ------------------------
        self.assertEqual(
            to_stripe_minor_units(amount=Decimal("0.01"), currency="USD"),
            1,
        )


# -- Test 2: invalid inputs ---------------------------------------------------

class InvalidInputsTest(TestCase):
    """Test 2: Invalid inputs using subtests for unsupported currencies,
    sub-cent values, zero/negative/non-finite/non-Decimal amounts."""

    def test_invalid_inputs(self):
        # -- subtest: unsupported currency JPY --------------------
        with self.assertRaises(StripeCurrencyValidationError) as ctx:
            to_stripe_minor_units(amount=Decimal(100), currency="JPY")
        self.assertIn("Unsupported", str(ctx.exception))

        # -- subtest: unsupported currency EUR --------------------
        with self.assertRaises(StripeCurrencyValidationError) as ctx:
            to_stripe_minor_units(amount=Decimal("20.00"), currency="EUR")
        self.assertIn("Unsupported", str(ctx.exception))

        # -- subtest: sub-cent value AUD 10.001 -------------------
        with self.assertRaises(StripeCurrencyValidationError) as ctx:
            to_stripe_minor_units(amount=Decimal("10.001"), currency="AUD")
        self.assertIn("sub-cent", str(ctx.exception).lower())

        # -- subtest: zero amount -------------------------------
        with self.assertRaises(StripeCurrencyValidationError):
            to_stripe_minor_units(amount=Decimal(0), currency="USD")

        # -- subtest: negative amount ---------------------------
        with self.assertRaises(StripeCurrencyValidationError):
            to_stripe_minor_units(amount=Decimal("-5.00"), currency="AUD")

        # -- subtest: non-finite (Infinity) ---------------------
        with self.assertRaises(StripeCurrencyValidationError):
            to_stripe_minor_units(amount=Decimal("Infinity"), currency="USD")

        # -- subtest: non-Decimal type (float) ------------------
        with self.assertRaises(StripeCurrencyValidationError):
            to_stripe_minor_units(amount=25.50, currency="AUD")

        # -- subtest: non-Decimal type (int) --------------------
        with self.assertRaises(StripeCurrencyValidationError):
            to_stripe_minor_units(amount=1000, currency="USD")

        # -- subtest: empty string currency ---------------------
        with self.assertRaises(StripeCurrencyValidationError):
            to_stripe_minor_units(amount=Decimal("10.00"), currency="")
