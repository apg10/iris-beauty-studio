"""Payment intent creation and manual payment domain services."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Protocol

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from apps.bookings.domain import (
    BookingNotFoundError,
    BookingStateError,
    BookingValidationError,
)
from apps.bookings.models import BookingHold, BookingPolicy
from apps.payments.models import Payment, ReconciliationCase

if TYPE_CHECKING:
    from apps.payments.models import RefundIntent


class PaymentProviderError(Exception):
    """Base error for provider operations."""


class PaymentDomainError(Exception):
    """Base error for payment domain operations."""


class PaymentProviderConfigurationError(PaymentProviderError):
    """Provider is installed but not configured for use."""


class PaymentProviderRetryableError(PaymentProviderError):
    """Transient provider error (network, rate-limit) that may succeed on retry."""


class PaymentProviderRejectedError(PaymentProviderError):
    """Permanent provider rejection (invalid request, auth failure)."""


@dataclass
class PaymentIntentResult:
    payment_id: int
    booking_hold_id: int
    provider: str
    provider_payment_id: str | None
    provider_client_secret: str | None
    amount: Decimal
    currency: str
    status: str
    created: bool = field(default=True, repr=False)


@dataclass
class CheckoutSessionResult:
    payment_id: int
    booking_hold_id: int
    checkout_session_id: str
    checkout_url: str
    amount: Decimal
    currency: str
    status: str
    created: bool = field(default=True, repr=False)


class PaymentIntentProvider(Protocol):
    def create_intent(
        self, *, amount: Decimal, currency: str, purpose: str, hold_id: int,
        idempotency_key: str, metadata: dict[str, str],
    ) -> tuple[str | None, str | None]:
        """Return (provider_payment_id, provider_client_secret)."""


def get_payment_intent_provider(provider: str) -> PaymentIntentProvider:
    if provider == Payment.Provider.STRIPE:
        from apps.payments.stripe_provider import StripePaymentIntentProvider

        return StripePaymentIntentProvider()
    raise PaymentProviderConfigurationError(f"Unsupported payment provider: {provider}")


def get_checkout_session_provider(provider: str):
    if provider == Payment.Provider.STRIPE:
        from apps.payments.stripe_provider import StripeCheckoutSessionProvider

        return StripeCheckoutSessionProvider()
    raise PaymentProviderConfigurationError(f"Unsupported payment provider: {provider}")


def _compute_deposit_amount(
    service_price: Decimal, policy: BookingPolicy
) -> Decimal:
    if policy.deposit_type == BookingPolicy.DepositType.FIXED:
        return min(service_price, policy.deposit_value)
    if policy.deposit_type == BookingPolicy.DepositType.PERCENTAGE:
        raw = (service_price * policy.deposit_value / Decimal(100)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return min(raw, service_price)
    # FULL
    return service_price


def _resolve_effective_policy(hold: BookingHold) -> BookingPolicy | None:
    if hold.service_id and hold.service.booking_policy_id is not None:
        try:
            return hold.service.booking_policy
        except BookingPolicy.DoesNotExist:
            pass
    return (
        BookingPolicy.objects.filter(tenant=hold.tenant, is_default=True).first()
    )


# ---- provider idempotency key derivation ------------------------------------

def _derive_provider_idempotency_key(payment_id: int) -> str:
    """Derive a stable provider idempotency key from a persisted Payment primary key.

    The key is deterministic and survives retries — it never changes for the same
    payment record.
    """
    return f"barberos:payment:{payment_id}"


def _derive_checkout_idempotency_key(hold: BookingHold) -> str:
    """Derive a stable checkout key without retaining raw credentials."""
    # Guest holds use their one-way capability hash. Authenticated holds do
    # not have a guest token, so bind the key to the server-owned hold,
    # tenant, and canonical customer identifiers instead.
    if hold.guest_token_hash:
        material = f"{hold.pk}:{hold.guest_token_hash}".encode()
    else:
        material = f"{hold.tenant_id}:{hold.pk}:customer:{hold.customer_id}".encode()
    digest = hashlib.sha256(material).hexdigest()
    return f"barberos:checkout:{digest}"


def create_booking_hold_payment_intent(
    *,
    tenant,
    hold_id,
    provider: str = Payment.Provider.STRIPE,
    now: datetime | None = None,
) -> PaymentIntentResult:
    """Create a provider-backed payment intent for the given booking hold.

    Returns an existing PENDING/PROCESSING payment idempotently when one is already
    linked to the hold, or creates a new Payment record otherwise.
    Raises domain errors on all invalid state / configuration paths.
    """
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")

    hold_state = BookingHold.objects.filter(pk=hold_id, tenant=tenant).only(
        "pk", "status", "expires_at"
    ).first()
    if hold_state is None:
        raise BookingNotFoundError("Booking hold was not found.")
    if hold_state.status == BookingHold.Status.EXPIRED:
        raise BookingStateError("Expired holds cannot create payment intents.")
    if hold_state.status != BookingHold.Status.ACTIVE:
        raise BookingStateError("Only ACTIVE holds can create payment intents.")
    if hold_state.expires_at <= now:
        BookingHold.objects.filter(
            pk=hold_state.pk,
            status=BookingHold.Status.ACTIVE,
        ).update(status=BookingHold.Status.EXPIRED)
        raise BookingStateError("Expired holds cannot create payment intents.")

    with transaction.atomic():
        hold = (
            BookingHold.objects.select_for_update()
            .filter(pk=hold_id, tenant=tenant)
            # Do not join nullable relations while locking the hold. PostgreSQL
            # rejects FOR UPDATE over the nullable side of an outer join.
            .select_related("service")
            .first()
        )
        if hold is None:
            raise BookingNotFoundError("Booking hold was not found.")

        if hold.status == BookingHold.Status.EXPIRED:
            raise BookingStateError("Expired holds cannot create payment intents.")
        if hold.status != BookingHold.Status.ACTIVE:
            raise BookingStateError("Only ACTIVE holds can create payment intents.")
        if hold.expires_at <= now:
            raise BookingStateError("Expired holds cannot create payment intents.")

        if hold.payment_id is not None:
            pending = (Payment.Status.PENDING, Payment.Status.PROCESSING)
            if hold.payment.status in pending:
                paid = hold.payment
                return PaymentIntentResult(
                    payment_id=paid.pk,
                    booking_hold_id=hold.pk,
                    provider=paid.provider,
                    provider_payment_id=paid.provider_payment_id,
                    provider_client_secret=paid.provider_client_secret,
                    amount=paid.amount,
                    currency=paid.currency,
                    status=paid.status,
                    created=False,
                )
            paid = hold.payment
            raise DjangoValidationError(
                f"Payment {paid.pk} has status '{paid.status}'. A new intent cannot replace it."
            )

        policy = _resolve_effective_policy(hold)
        if policy is None:
            raise BookingValidationError("An effective booking policy is required.")
        amount = _compute_deposit_amount(hold.service.price, policy)
        if policy.deposit_type == BookingPolicy.DepositType.NONE:
            raise BookingValidationError("No payment is required for this hold.")
        if amount <= Decimal("0.00"):
            raise BookingValidationError("Computed deposit amount must be positive.")
        purpose = (
            Payment.Purpose.FULL_PAYMENT
            if policy.deposit_type == BookingPolicy.DepositType.FULL
            else Payment.Purpose.DEPOSIT
        )

        provider_inst = get_payment_intent_provider(provider)

        paid = Payment.objects.create(
            tenant=hold.tenant,
            customer=hold.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=hold.pk,
            payment_purpose=purpose,
            provider=provider,
            amount=amount,
            currency=hold.service.currency,
            status=Payment.Status.PENDING,
            metadata={"booking_hold_id": hold.pk, "service_id": hold.service_id},
        )
        paid.full_clean()
        paid.save()
        hold.payment = paid
        hold.save(update_fields=["payment"])

    # Derive a stable provider idempotency key from the persisted Payment.
    provider_idem_key = _derive_provider_idempotency_key(paid.pk)

    # Build server-owned metadata; stringify all values, empty string for nullable customer.
    safe_metadata: dict[str, str] = {
        "tenant_id": str(paid.tenant_id),
        "payment_id": str(paid.pk),
        "booking_hold_id": str(hold.pk),
        "customer_id": str(paid.customer_id) if paid.customer_id else "",
    }

    provider_payment_id, provider_client_secret = provider_inst.create_intent(
        amount=paid.amount,
        currency=paid.currency,
        purpose=paid.payment_purpose,
        hold_id=hold.pk,
        idempotency_key=provider_idem_key,
        metadata=safe_metadata,
    )
    paid.provider_payment_id = provider_payment_id
    paid.provider_client_secret = provider_client_secret
    paid.status = Payment.Status.PROCESSING
    paid.full_clean()
    paid.save(update_fields=["provider_payment_id", "provider_client_secret", "status", "updated_at"])

    return PaymentIntentResult(
        payment_id=paid.pk,
        booking_hold_id=hold.pk,
        provider=paid.provider,
        provider_payment_id=paid.provider_payment_id,
        provider_client_secret=paid.provider_client_secret,
        amount=paid.amount,
        currency=paid.currency,
        status=paid.status,
    )


class BookingHoldQuoteUnavailableError(BookingValidationError):
    """Hold lacks a complete frozen quote required for payment derivation."""


def create_customer_booking_hold_payment_intent(
    *,
    tenant,
    customer,
    hold_id,
    idempotency_key,
    provider=Payment.Provider.STRIPE,
    now=None,
) -> PaymentIntentResult:
    """Create a customer-backed payment intent for a booking-hold using frozen quote values.

    The function scopes the hold lookup to *tenant + customer* so that unknown or
    foreign holds never leak into this flow.  It requires a non-empty idempotency
    key (≤255 chars), an ACTIVE unexpired hold, and a **complete** frozen quote
    snapshot on the hold.  Amount, currency, and purpose are derived exclusively
    from the hold's stored snapshots — never from mutable Service or BookingPolicy
    models.

    Idempotency: the same tenant/customer/key combination for the same hold that
    already has a PENDING/PROCESSING payment is returned with ``created=False``.

    Raises:
        BookingNotFoundError – when no hold matches tenant+customer+id.
        BookingStateError – when the hold is not ACTIVE / unexpired.
        BookingHoldQuoteUnavailableError – when any quote snapshot field is missing.
        BookingValidationError – on zero due-now or invalid key length.
    """
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")

    # ---- validate idempotency key early (before DB work) ---------------------
    if not idempotency_key or not isinstance(idempotency_key, str):
        raise BookingValidationError("idempotency_key must be a non-empty string.")
    if len(idempotency_key) > 255:
        raise BookingValidationError("idempotency_key must be at most 255 characters.")

    new_provider_inst: PaymentIntentProvider | None = None

    # ---- scope hold lookup to tenant + customer -------------------------------
    hold_state = (
        BookingHold.objects.filter(pk=hold_id, tenant=tenant, customer=customer)
        .only("pk", "status", "expires_at")
        .first()
    )
    if hold_state is None:
        raise BookingNotFoundError("Booking hold was not found.")
    if hold_state.status == BookingHold.Status.EXPIRED:
        raise BookingStateError("Expired holds cannot create payment intents.")
    if hold_state.status != BookingHold.Status.ACTIVE:
        raise BookingStateError("Only ACTIVE holds can create payment intents.")
    if hold_state.expires_at <= now:
        BookingHold.objects.filter(
            pk=hold_state.pk, status=BookingHold.Status.ACTIVE
        ).update(status=BookingHold.Status.EXPIRED)
        raise BookingStateError("Expired holds cannot create payment intents.")

    with transaction.atomic():
        hold = (
            BookingHold.objects.select_for_update()
            .filter(pk=hold_id, tenant=tenant, customer=customer)
            .first()
        )
        if hold is None:
            raise BookingNotFoundError("Booking hold was not found.")
        if hold.status == BookingHold.Status.EXPIRED:
            raise BookingStateError("Expired holds cannot create payment intents.")
        if hold.status != BookingHold.Status.ACTIVE:
            raise BookingStateError("Only ACTIVE holds can create payment intents.")
        if hold.expires_at <= now:
            raise BookingStateError("Expired holds cannot create payment intents.")

        # ---- enforce existing hold.payment link before any new creation --------
        pending_statuses = (Payment.Status.PENDING, Payment.Status.PROCESSING)

        is_new_payment = True

        if hold.payment_id is not None:
            paid = hold.payment
            if paid.status in pending_statuses and paid.idempotency_key == idempotency_key:
                if paid.provider_payment_id and paid.provider_client_secret:
                    # Already bound — idempotent return without provider call.
                    return PaymentIntentResult(
                        payment_id=paid.pk,
                        booking_hold_id=hold.pk,
                        provider=paid.provider,
                        provider_payment_id=paid.provider_payment_id,
                        provider_client_secret=paid.provider_client_secret,
                        amount=paid.amount,
                        currency=paid.currency,
                        status=paid.status,
                        created=False,
                    )
                # Unbound PENDING — keep the link; caller will bind outside txn.
                is_new_payment = False
            elif paid.status == Payment.Status.FAILED:
                if paid.idempotency_key == idempotency_key:
                    raise BookingStateError(
                        "The linked payment has failed; use a new idempotency key to create a replacement intent."
                    )
                # Preserve the terminal Payment for audit. A fresh local key may
                # create one replacement from the hold's frozen quote below.
            else:
                raise BookingStateError(
                    "This hold already has a linked payment; a new intent cannot be created or relinked."
                )

        # ---- cross-hold key-collision check (hold has no payment yet) ---------
        if is_new_payment:
            existing = (
                Payment.objects.filter(
                    tenant=hold.tenant,
                    customer=hold.customer,
                    idempotency_key=idempotency_key,
                )
                .first()
            )
            if existing is not None:
                raise BookingValidationError(
                    "Idempotency key is already in use for a different hold."
                )

        # ---- require complete frozen quote on the hold ------------------------
        if is_new_payment:
            _assert_complete_quote(hold)

            # Currency must be non-empty; an empty snapshot currency is unavailable.
            if not hold.currency or not hold.currency.strip():
                raise BookingHoldQuoteUnavailableError(
                    "The booking hold snapshot currency is empty or invalid."
                )

            # ---- derive amount, purpose from hold snapshots only -----------------
            due_now = hold.due_now_amount
            if due_now is None or due_now <= Decimal("0.00"):
                raise BookingValidationError(
                    "No payment is required for this hold because the due-now amount is zero."
                )

            policy_snap = hold.booking_policy_snapshot or {}
            deposit_type = policy_snap.get("deposit_type")
            if deposit_type == BookingPolicy.DepositType.FULL:
                purpose = Payment.Purpose.FULL_PAYMENT
            else:
                purpose = Payment.Purpose.DEPOSIT

        # ---- persist new PENDING payment with idempotency key ---------------
        if is_new_payment:
            new_provider_inst = get_payment_intent_provider(provider)
            paid = Payment.objects.create(
                tenant=hold.tenant,
                customer=hold.customer,
                context_type=Payment.ContextType.BOOKING,
                context_id=hold.pk,
                payment_purpose=purpose,
                provider=provider,
                amount=due_now,
                currency=hold.currency,
                status=Payment.Status.PENDING,
                idempotency_key=idempotency_key,
                metadata={"booking_hold_id": hold.pk},
            )
            paid.full_clean()
            paid.save(update_fields=["idempotency_key", "metadata"])
            hold.payment = paid
            hold.save(update_fields=["payment"])

    # ---- single provider-binding call outside the transaction ---------------
    return _bind_provider_intent(paid, hold, provider, is_new_payment, new_provider_inst)


def create_customer_booking_checkout_session(
    *,
    tenant,
    customer,
    hold_id,
    idempotency_key,
    provider=Payment.Provider.STRIPE,
    now=None,
) -> CheckoutSessionResult:
    """Create a hosted Checkout Session from a guest hold's frozen quote.

    Ownership is enforced by ``tenant + customer + hold_id``.  The local
    Payment row is created before the provider call and is the durable anchor
    for retries and webhook correlation.
    """
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")
    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise BookingValidationError("idempotency_key must be a non-empty string.")
    if len(idempotency_key) > 255:
        raise BookingValidationError("idempotency_key must be at most 255 characters.")

    from django.conf import settings

    with transaction.atomic():
        hold = (
            BookingHold.objects.select_for_update()
            .filter(pk=hold_id, tenant=tenant, customer=customer)
            .select_related("service")
            .first()
        )
        if hold is None:
            raise BookingNotFoundError("Booking hold was not found.")
        if hold.status == BookingHold.Status.EXPIRED or hold.expires_at <= now:
            if hold.status == BookingHold.Status.ACTIVE:
                hold.status = BookingHold.Status.EXPIRED
                hold.save(update_fields=["status"])
            raise BookingStateError("Expired holds cannot create checkout sessions.")
        if hold.status != BookingHold.Status.ACTIVE:
            raise BookingStateError("Only ACTIVE holds can create checkout sessions.")
        _assert_complete_quote(hold)
        if hold.due_now_amount <= Decimal("0.00"):
            raise BookingValidationError("No payment is required for this hold.")
        checkout_idempotency_key = _derive_checkout_idempotency_key(hold)

        # Stripe Checkout requires an expiry between 30 minutes and 24 hours
        # from creation. Recheck the bound while the hold row is locked so a
        # near-expiry hold cannot be given a session that outlives it.
        locked_now = timezone.now()
        remaining_lifetime = hold.expires_at - locked_now
        if remaining_lifetime < timedelta(0):
            hold.status = BookingHold.Status.EXPIRED
            hold.save(update_fields=["status"])
            raise BookingStateError("Expired holds cannot create checkout sessions.")
        if not timedelta(minutes=30) <= remaining_lifetime <= timedelta(hours=24):
            raise BookingStateError(
                "Hold expiry must be between 30 minutes and 24 hours for checkout."
            )

        if hold.payment_id is not None:
            payment = hold.payment
            if payment.status not in (Payment.Status.PENDING, Payment.Status.PROCESSING):
                raise BookingStateError("This hold already has a terminal payment.")
            if payment.idempotency_key != checkout_idempotency_key:
                raise BookingStateError("This hold already has a checkout session for another idempotency key.")
            if payment.provider_checkout_session_id:
                checkout_url = payment.metadata.get("checkout_url", "")
                if checkout_url:
                    return CheckoutSessionResult(
                        payment_id=payment.pk,
                        booking_hold_id=hold.pk,
                        checkout_session_id=payment.provider_checkout_session_id,
                        checkout_url=checkout_url,
                        amount=payment.amount,
                        currency=payment.currency,
                        status=payment.status,
                        created=False,
                    )
            raise BookingStateError("Checkout session is pending provider binding; retry with the same key.")

        provider_inst = get_checkout_session_provider(provider)
        payment = Payment.objects.create(
            tenant=tenant,
            customer=customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=hold.pk,
            payment_purpose=(
                Payment.Purpose.FULL_PAYMENT
                if hold.booking_policy_snapshot.get("deposit_type") == BookingPolicy.DepositType.FULL
                else Payment.Purpose.DEPOSIT
            ),
            provider=provider,
            amount=hold.due_now_amount,
            currency=hold.currency,
            status=Payment.Status.PENDING,
            idempotency_key=checkout_idempotency_key,
            metadata={"booking_hold_id": hold.pk, "service_id": hold.service_id},
        )
        payment.full_clean()
        payment.save()
        hold.payment = payment
        hold.save(update_fields=["payment"])

    session_expiry = int(hold.expires_at.timestamp())
    success_url = getattr(settings, "CUSTOMER_CHECKOUT_SUCCESS_URL", "barberos-customer://booking/success")
    cancel_url = getattr(settings, "CUSTOMER_CHECKOUT_CANCEL_URL", "barberos-customer://booking/cancel")
    session_result = provider_inst.create_session(
        amount=payment.amount,
        currency=payment.currency,
        purpose=payment.payment_purpose,
        hold_id=hold.pk,
        payment_id=payment.pk,
        idempotency_key=f"barberos:checkout:{payment.pk}",
        expires_at=session_expiry,
        success_url=success_url,
        cancel_url=cancel_url,
        metadata={"tenant_id": str(tenant.pk), "payment_id": str(payment.pk)},
        description=hold.service_name_snapshot or "BarberOS booking deposit",
    )
    # Keep compatibility with provider test doubles written before the provider
    # began returning the PaymentIntent ID.  The real Stripe adapter returns all
    # three values, and the ID is also bound from the completion webhook when
    # Stripe does not expose it until the session is paid.
    session_id, checkout_url = session_result[:2]
    provider_payment_id = session_result[2] if len(session_result) > 2 else None
    if not isinstance(provider_payment_id, str):
        provider_payment_id = None
    payment.provider_checkout_session_id = session_id
    payment.provider_payment_id = provider_payment_id
    payment.status = Payment.Status.PROCESSING
    payment.metadata = {**payment.metadata, "checkout_url": checkout_url}
    payment.full_clean()
    payment.save(
        update_fields=[
            "provider_checkout_session_id",
            "provider_payment_id",
            "status",
            "metadata",
            "updated_at",
        ]
    )
    return CheckoutSessionResult(
        payment_id=payment.pk,
        booking_hold_id=hold.pk,
        checkout_session_id=session_id,
        checkout_url=checkout_url,
        amount=payment.amount,
        currency=payment.currency,
        status=payment.status,
    )


class RefundInitiationError(PaymentDomainError):
    """Failed to initiate a refund for a late-payment scenario."""


def create_refund_intent(
    *,
    payment: Payment,
    hold_id: int,
    reason: str = "Late payment: booking hold expired before confirmation",
) -> tuple[ReconciliationCase, RefundIntent]:
    """Initiate a refund for a late-payment scenario.

    Creates a reconciliation case and a PENDING refund intent before calling
    Stripe.  The provider call uses a stable idempotency key derived from the
    durable case and payment IDs.
    """
    from apps.payments.models import RefundIntent
    from apps.payments.stripe_provider import StripeRefundProvider

    hold = BookingHold.objects.filter(pk=hold_id).first()
    if hold is None:
        raise BookingNotFoundError("Booking hold was not found in the given tenant scope.")
    if payment.tenant_id != hold.tenant_id:
        raise BookingValidationError("Payment and booking hold must belong to the same tenant.")

    case = ReconciliationCase.objects.create(
        payment=payment,
        hold=hold,
        status=ReconciliationCase.Status.PENDING,
        decision=ReconciliationCase.Decision.REFUND,
        reason=reason,
    )
    refund_intent = RefundIntent.objects.create(
        reconciliation_case=case,
        payment=payment,
        amount=payment.amount,
        currency=payment.currency,
        status=RefundIntent.Status.PENDING,
    )

    try:
        provider = StripeRefundProvider()
        payment_intent_id = payment.provider_payment_id or ""
        if not payment_intent_id:
            raise PaymentProviderRejectedError(
                "A Stripe PaymentIntent ID is required to refund this payment."
            )
        provider_refund_id = provider.refund_payment(
            payment_intent_id=payment_intent_id,
            amount=int(payment.amount * 100),
            reason="duplicate",
            idempotency_key=f"refund-{case.pk}-{payment.pk}",
        )
    except (
        PaymentProviderConfigurationError,
        PaymentProviderRetryableError,
        PaymentProviderRejectedError,
    ) as exc:
        refund_intent.status = RefundIntent.Status.FAILED
        refund_intent.error_message = str(exc)
        refund_intent.save(update_fields=["status", "error_message", "updated_at"])
        case.status = ReconciliationCase.Status.REFUND_FAILED
        case.save(update_fields=["status"])
        raise RefundInitiationError(f"Refund initiation failed: {exc}") from exc

    refund_intent.provider_refund_id = provider_refund_id
    refund_intent.status = RefundIntent.Status.SUCCEEDED
    refund_intent.save(
        update_fields=["provider_refund_id", "status", "updated_at"]
    )

    case.status = ReconciliationCase.Status.REFUND_INITIATED
    case.save(update_fields=["status"])

    return case, refund_intent


# ---- provider-binding helper (called after DB transaction) -------------------


def _bind_provider_intent(
    paid: Payment,
    hold: BookingHold,
    provider: str,
    created: bool,
    provider_inst: PaymentIntentProvider | None = None,
) -> PaymentIntentResult:
    """Call the provider using the same stable key and bind results on success.

    Uses a deterministic ``barberos:payment:<payment_id>`` idempotency key so that
    every retry for the same persisted Payment hits the *same* provider-side intent.

    On retryable error the Payment stays PENDING and the hold.payment link is
    preserved — the caller may retry later with the same client key to recover.

    Returns ``created=True`` for a freshly persisted payment, ``created=False``
    when retrying an existing unbound PENDING payment.
    """
    if provider_inst is None:
        provider_inst = get_payment_intent_provider(provider)
    provider_idem_key = _derive_provider_idempotency_key(paid.pk)

    safe_metadata: dict[str, str] = {
        "tenant_id": str(paid.tenant_id),
        "payment_id": str(paid.pk),
        "booking_hold_id": str(hold.pk),
        "customer_id": str(paid.customer_id) if paid.customer_id else "",
    }

    provider_payment_id, provider_client_secret = provider_inst.create_intent(
        amount=paid.amount,
        currency=paid.currency,
        purpose=paid.payment_purpose,
        hold_id=hold.pk,
        idempotency_key=provider_idem_key,
        metadata=safe_metadata,
    )
    paid.provider_payment_id = provider_payment_id
    paid.provider_client_secret = provider_client_secret
    paid.status = Payment.Status.PROCESSING
    paid.full_clean()
    paid.save(update_fields=["provider_payment_id", "provider_client_secret", "status", "updated_at"])

    return PaymentIntentResult(
        payment_id=paid.pk,
        booking_hold_id=hold.pk,
        provider=paid.provider,
        provider_payment_id=paid.provider_payment_id,
        provider_client_secret=paid.provider_client_secret,
        amount=paid.amount,
        currency=paid.currency,
        status=paid.status,
        created=created,
    )


# ---- snapshot completeness helper -------------------------------------------

_REQUIRED_QUOTE_FIELDS = (
    "service_name_snapshot",
    "service_price_snapshot",
    "duration_minutes_snapshot",
    "buffer_before_minutes_snapshot",
    "buffer_after_minutes_snapshot",
    "currency",
    "subtotal_amount",
    "due_now_amount",
    "remaining_amount",
    "booking_policy_snapshot",
)


def _assert_complete_quote(hold: BookingHold) -> None:
    """Raise ``BookingHoldQuoteUnavailableError`` when any quote snapshot field is missing."""
    for field_name in _REQUIRED_QUOTE_FIELDS:
        if getattr(hold, field_name) is None:
            raise BookingHoldQuoteUnavailableError(
                "The booking hold lacks a complete frozen quote. "
                f"Missing or null snapshot field: {field_name}."
            )


MANUAL_PROVIDERS = frozenset({"CASH", "CARD_IN_PERSON", "MANUAL"})


def record_manual_booking_payment(
    *,
    tenant,
    booking_id: int,
    amount: Decimal,
    provider: str,
    note: str = "",
    reference: str = "",
    now: datetime | None = None,
) -> Payment:
    """Record a manual/in-person payment against an existing tenant-owned booking.

    Returns the created ``Payment`` instance.
    Raises **BookingNotFoundError** when the booking is absent in tenant scope.
    Raises **BookingValidationError** on invalid provider or amount exceeding remaining balance.
    """
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")

    if provider not in MANUAL_PROVIDERS:
        raise BookingValidationError(
            f"Invalid provider '{provider}'. Only {sorted(MANUAL_PROVIDERS)} are allowed."
        )

    if amount <= Decimal("0.00"):
        raise BookingValidationError("Amount must be greater than zero.")

    # Import here to avoid circular imports with apps.bookings.domain.
    from apps.bookings.models import Booking

    safe_note = str(note).strip() if note else ""
    safe_reference = str(reference).strip() if reference else ""

    built_metadata: dict = {"recording": "manual_payment"}
    if safe_note:
        built_metadata["note"] = safe_note
    if safe_reference:
        built_metadata["reference"] = safe_reference

    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .filter(pk=booking_id, tenant=tenant)
            .select_related("customer")
            .first()
        )
        if booking is None:
            raise BookingNotFoundError(
                "The requested booking was not found in this tenant scope."
            )

        if amount > booking.remaining_amount:
            raise BookingValidationError(
                f"Payment amount {amount} cannot exceed the booking remaining balance {booking.remaining_amount}."
            )

        payment = Payment.objects.create(
            tenant=tenant,
            customer=booking.customer if booking.customer_id else None,
            context_type=Payment.ContextType.BOOKING,
            context_id=booking.pk,
            payment_purpose=Payment.Purpose.REMAINING_BALANCE,
            provider=provider,
            amount=amount,
            currency=booking.currency if booking.currency else "USD",
            status=Payment.Status.SUCCEEDED,
            metadata=built_metadata,
        )
        payment.full_clean()
        payment.save()
        booking.remaining_amount -= amount
        booking.full_clean()
        booking.save(update_fields=["remaining_amount", "updated_at"])

    return payment
