"""Stripe provider-local currency conversion utilities."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError


class StripeCurrencyValidationError(ValidationError):
    """Unsupported or invalid currency/amount for Stripe minor-unit conversion."""


# Only these currencies are supported for customer booking holds.
_SUPPORTED_CURRENCIES = frozenset({"AUD", "USD"})


def to_stripe_minor_units(*, amount: Decimal, currency: str) -> int:
    """Convert a positive ``Decimal`` amount in a supported currency to Stripe minor units.

    Validation order (fail-fast):
        1. Currency must be one of the supported set (AUD, USD).
        2. Amount must be an instance of ``Decimal``.
        3. Amount must be strictly positive and finite.
        4. Amount must not have sub-cent precision (i.e. exactly representable in
           two decimal places).

    Returns the exact minor-unit integer *without* any rounding — values with
    sub-cent digits are rejected rather than silently truncated.
    """
    # ---- currency validation --------------------------------------------------
    if not isinstance(currency, str) or not currency.strip():
        raise StripeCurrencyValidationError("Currency must be a non-empty string.")
    currency_upper = currency.strip().upper()
    if currency_upper not in _SUPPORTED_CURRENCIES:
        raise StripeCurrencyValidationError(
            f"Unsupported currency '{currency}'. Only {_sorted(_SUPPORTED_CURRENCIES)} are allowed."
        )

    # ---- amount validation ----------------------------------------------------
    if not isinstance(amount, Decimal):
        raise StripeCurrencyValidationError("Amount must be a Decimal instance.")

    if not amount.is_finite():
        raise StripeCurrencyValidationError("Amount must be finite.")

    if amount <= Decimal(0):
        raise StripeCurrencyValidationError("Amount must be strictly positive.")

    # Reject sub-cent values: if the value differs from its two-decimal-place
    # truncation it has more than two decimal digits and cannot be represented.
    truncated = amount.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    if truncated != amount:
        raise StripeCurrencyValidationError(
            f"Amount {amount} has sub-cent precision not representable in minor units."
        )

    # Exact conversion: multiply by 100 and truncate to integer.
    return int((amount * Decimal(100)).to_integral_value())


def _sorted(frozenset_: frozenset) -> str:
    """Return a sorted, comma-separated string for use in error messages."""
    return ", ".join(sorted(frozenset_))


# ---- Stripe PaymentIntent provider ------------------------------------------

class StripePaymentIntentProvider:
    """Stripe-backed ``PaymentIntentProvider`` implementation.

    Reads the secret key from Django settings at instantiation time.
    Never logs, returns, serialises, or stores the secret outside the
    per-request ``api_key`` argument passed to the Stripe SDK.
    """

    def __init__(self) -> None:
        self._secret_key: str = getattr(settings, "STRIPE_SECRET_KEY", "")
        if not self._secret_key or not self._secret_key.strip():
            from apps.payments.domain import PaymentProviderConfigurationError
            raise PaymentProviderConfigurationError("Stripe secret key is missing or empty.")

    def create_intent(
        self, *, amount: Decimal, currency: str, purpose: str, hold_id: int,
        idempotency_key: str, metadata: dict[str, str],
    ) -> tuple[str | None, str | None]:
        """Create a Stripe PaymentIntent via the ``stripe`` SDK.

        Uses per-call ``api_key`` — never touches global Stripe configuration.

        Translates Stripe SDK errors into internal taxonomy with sanitized messages.
        """
        import stripe

        from apps.payments.domain import (
            PaymentProviderConfigurationError,
            PaymentProviderRejectedError,
            PaymentProviderRetryableError,
        )

        currency_upper = currency.strip().upper()
        minor_amount = to_stripe_minor_units(amount=amount, currency=currency_upper)

        safe_metadata: dict[str, str] = {k: v for k, v in metadata.items()}

        try:
            intent = stripe.PaymentIntent.create(
                amount=minor_amount,
                currency=currency_upper.lower(),
                idempotency_key=idempotency_key,
                metadata=safe_metadata,
                api_key=self._secret_key,
            )
        except (stripe.error.APIConnectionError, stripe.error.APIError) as exc:
            raise PaymentProviderRetryableError("Payment provider temporarily unavailable.") from exc
        except stripe.error.RateLimitError as exc:
            raise PaymentProviderRetryableError("Payment provider rate-limited; retry later.") from exc
        except stripe.error.AuthenticationError as exc:
            raise PaymentProviderConfigurationError("Payment provider authentication failed.") from exc
        except stripe.error.InvalidRequestError as exc:
            raise PaymentProviderRejectedError("Payment request was invalid.") from exc
        except stripe.error.StripeError as exc:
            raise PaymentProviderRejectedError("Payment provider rejected the request.") from exc

        return (intent.get("id"), intent.get("client_secret"))


class StripeCheckoutSessionProvider:
    """Stripe Checkout Session adapter used by the public booking flow.

    Checkout is intentionally separate from the established PaymentIntent
    adapter.  Both adapters are test-mode only in this customer slice.
    """

    def __init__(self) -> None:
        self._secret_key: str = getattr(settings, "STRIPE_SECRET_KEY", "")
        if not self._secret_key or not self._secret_key.strip():
            from apps.payments.domain import PaymentProviderConfigurationError

            raise PaymentProviderConfigurationError("Stripe secret key is missing or empty.")
        if not self._secret_key.startswith("sk_test_"):
            from apps.payments.domain import PaymentProviderConfigurationError

            raise PaymentProviderConfigurationError("Customer checkout requires a Stripe test-mode key.")

    def create_session(
        self,
        *,
        amount: Decimal,
        currency: str,
        purpose: str,
        hold_id: int,
        payment_id: int,
        idempotency_key: str,
        expires_at: int,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
        description: str,
    ) -> tuple[str, str, str | None]:
        """Create one hosted Checkout Session and return ``(id, url, payment_intent_id)``."""
        import stripe  # noqa: local import

        from apps.payments.domain import (
            PaymentProviderConfigurationError,
            PaymentProviderRejectedError,
            PaymentProviderRetryableError,
        )

        minor_amount = to_stripe_minor_units(amount=amount, currency=currency.upper())
        try:
            session = stripe.checkout.Session.create(
                mode="payment",
                line_items=[
                    {
                        "price_data": {
                            "currency": currency.lower(),
                            "product_data": {"name": description},
                            "unit_amount": minor_amount,
                        },
                        "quantity": 1,
                    }
                ],
                success_url=success_url,
                cancel_url=cancel_url,
                client_reference_id=str(hold_id),
                expires_at=expires_at,
                metadata={**metadata, "payment_id": str(payment_id), "booking_hold_id": str(hold_id)},
                payment_intent_data={"metadata": metadata},
                api_key=self._secret_key,
                idempotency_key=idempotency_key,
            )
        except (stripe.error.APIConnectionError, stripe.error.APIError, stripe.error.RateLimitError) as exc:
            raise PaymentProviderRetryableError("Payment provider temporarily unavailable.") from exc
        except stripe.error.AuthenticationError as exc:
            raise PaymentProviderConfigurationError("Payment provider authentication failed.") from exc
        except stripe.error.InvalidRequestError as exc:
            raise PaymentProviderRejectedError("Payment checkout request was invalid.") from exc
        except stripe.error.StripeError as exc:
            raise PaymentProviderRejectedError("Payment provider rejected the checkout request.") from exc

        session_id = session.get("id")
        session_url = session.get("url")
        if not session_id or not session_url:
            raise PaymentProviderRejectedError("Payment provider returned an incomplete checkout session.")
        payment_intent = session.get("payment_intent")
        if isinstance(payment_intent, dict):
            payment_intent = payment_intent.get("id")
        if not isinstance(payment_intent, str):
            payment_intent = None
        return session_id, session_url, payment_intent


class StripeRefundProvider:
    """Stripe-backed refund operations for late-payment reconciliation."""

    def __init__(self) -> None:
        self._secret_key: str = getattr(settings, "STRIPE_SECRET_KEY", "")
        if not self._secret_key or not self._secret_key.strip():
            from apps.payments.domain import PaymentProviderConfigurationError

            raise PaymentProviderConfigurationError("Stripe secret key is missing or empty.")
        if not self._secret_key.startswith("sk_test_"):
            from apps.payments.domain import PaymentProviderConfigurationError

            raise PaymentProviderConfigurationError("Refund requires a Stripe test-mode key.")

    def refund_payment(
        self,
        *,
        payment_intent_id: str,
        amount: int | None = None,
        reason: str = "duplicate",
        idempotency_key: str | None = None,
    ) -> str:
        """Create a Stripe refund for a PaymentIntent.

        Returns the provider refund ID (e.g. ``re_...``).  Provider failures are
        translated into the payment domain's retryable/rejected error taxonomy.
        """
        import stripe

        from apps.payments.domain import (
            PaymentProviderConfigurationError,
            PaymentProviderRejectedError,
            PaymentProviderRetryableError,
        )

        try:
            kwargs: dict = {"payment_intent": payment_intent_id, "api_key": self._secret_key}
            if amount is not None:
                kwargs["amount"] = amount
            if reason:
                kwargs["reason"] = reason
            if idempotency_key:
                kwargs["idempotency_key"] = idempotency_key

            refund = stripe.Refund.create(**kwargs)
        except (stripe.error.APIConnectionError, stripe.error.APIError, stripe.error.RateLimitError) as exc:
            raise PaymentProviderRetryableError("Refund temporarily unavailable.") from exc
        except stripe.error.AuthenticationError as exc:
            raise PaymentProviderConfigurationError("Refund authentication failed.") from exc
        except stripe.error.InvalidRequestError as exc:
            raise PaymentProviderRejectedError("Refund request was invalid.") from exc
        except stripe.error.StripeError as exc:
            raise PaymentProviderRejectedError("Refund rejected by provider.") from exc

        refund_id = refund.get("id")
        if not refund_id:
            raise PaymentProviderRejectedError("Provider returned incomplete refund.")
        return refund_id
