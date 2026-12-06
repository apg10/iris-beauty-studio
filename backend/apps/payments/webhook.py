"""Stripe webhook event handling with idempotency and Payment status processing."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings as dj_settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.payments.models import Payment, WebhookEvent


class WebhookError(Exception):
    """Base webhook error."""


class WebhookSignatureError(WebhookError):
    """Webhook signature verification failed."""


class WebhookConfigurationError(WebhookError):
    """Webhook secret not configured."""


# Valid Stripe event types mapped to Payment.Status.
VALID_EVENT_TRANSITIONS: dict[str, str] = {
    "payment_intent.succeeded": Payment.Status.SUCCEEDED,
    "payment_intent.payment_failed": Payment.Status.FAILED,
    "payment_intent.canceled": Payment.Status.CANCELLED,
    "payment_intent.processing": Payment.Status.PROCESSING,
    "checkout.session.completed": Payment.Status.SUCCEEDED,
    "checkout.session.async_payment_succeeded": Payment.Status.SUCCEEDED,
    "checkout.session.async_payment_failed": Payment.Status.FAILED,
}

# Allowed state transitions per current Payment status.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    Payment.Status.PENDING: frozenset(
        [Payment.Status.PROCESSING, Payment.Status.SUCCEEDED, Payment.Status.FAILED, Payment.Status.CANCELLED]
    ),
    Payment.Status.PROCESSING: frozenset(
        [Payment.Status.SUCCEEDED, Payment.Status.FAILED, Payment.Status.CANCELLED]
    ),
    # Terminal statuses — no further valid transitions.
    Payment.Status.SUCCEEDED: frozenset(),
    Payment.Status.FAILED: frozenset(),
    Payment.Status.CANCELLED: frozenset(),
}


# Minimal parsed event envelope returned by ``parse_stripe_event``.
@dataclass
class StripeEventEnvelope:
    id: str  # provider_event_id (e.g. "evt_...")
    type: str  # e.g. "payment_intent.succeeded"
    payment_intent_id: str | None  # e.g. "pi_..."
    checkout_session_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


def _verify_stripe_signature(raw_payload: bytes, signature_header: str | None) -> bool:
    """Verify Stripe ``stripe-signature`` header (HMAC-SHA256 over <ts>.<body>).

    Stripe includes multiple signatures for different timestamps in the same header.
    We accept if *any* valid timestamp/signature pair is present.
    Returns True on success; raises :exc:`WebhookSignatureError` or
    :exc:`WebhookConfigurationError` on failure.
    """
    secret = getattr(dj_settings, "STRIPE_WEBHOOK_SECRET", "")
    if not secret:
        raise WebhookConfigurationError("STRIPE_WEBHOOK_SECRET is not configured.")

    if not signature_header:
        raise WebhookSignatureError("Missing stripe-signature header.")

    timestamp: str | None = None
    signatures: list[str] = []
    for part in signature_header.split(","):
        part = part.strip()
        if "=" not in part:
            continue
        key, val = part.split("=", 1)
        if key == "t":
            timestamp = val
        elif key == "v1" and val:
            signatures.append(val)

    if not timestamp:
        raise WebhookSignatureError("No timestamp in stripe-signature header.")
    if not signatures:
        raise WebhookSignatureError("No v1 signature in stripe-signature header.")

    signed_payload = timestamp.encode("utf-8") + b"." + raw_payload
    expected_hex = hmac.new(
        secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()

    for signature in signatures:
        if hmac.compare_digest(expected_hex, signature):
            return True

    raise WebhookSignatureError("Webhook signature does not match.")


def validate_webhook_signature(raw_payload: bytes, signature_header: str | None) -> bool:
    """Return ``True`` when the signature is valid for the configured secret."""
    try:
        _verify_stripe_signature(raw_payload, signature_header)
        return True
    except (WebhookSignatureError, WebhookConfigurationError):
        return False


def parse_stripe_event(raw_body: bytes) -> StripeEventEnvelope:
    """Parse a Stripe webhook payload into a typed envelope."""
    body_text = raw_body.decode("utf-8", errors="replace")
    data: dict[str, Any] = json.loads(body_text) if body_text.strip() else {}

    evt_id = data.get("id") or ""
    evt_type = data.get("type") or ""
    pi_data = data.get("data", {}) if isinstance(data.get("data"), dict) else {}
    pi_obj = pi_data.get("object", {}) if isinstance(pi_data, dict) else {}

    payment_intent_id: str | None = None
    # Top-level ``id`` may be the PaymentIntent id (for older Stripe payloads).
    if data.get("object") and isinstance(data["object"], dict):
        payment_intent_id = data["object"].get("id")
    if not payment_intent_id:
        payment_intent_id = pi_obj.get("id")

    checkout_session_id = None
    if evt_type.startswith("checkout.session."):
        checkout_session_id = pi_obj.get("id") or data.get("id")

    return StripeEventEnvelope(
        id=evt_id,
        type=evt_type,
        payment_intent_id=payment_intent_id,
        checkout_session_id=checkout_session_id,
        payload=data,
    )


def is_webhook_secret_configured() -> bool:
    """Return ``True`` when a webhook secret is configured."""
    return bool(getattr(dj_settings, "STRIPE_WEBHOOK_SECRET", ""))


# ---------------------------------------------------------------------------
# Idempotent event consumption (domain logic)
# ---------------------------------------------------------------------------

@transaction.atomic
def consume_webhook_event(
    *,
    provider_event_id: str,
    event_type: str,
    raw_payload: bytes,
) -> WebhookEvent:
    """Process a webhook event idempotently for the BarberOS Payment layer.

    * If ``provider_event_id`` already exists in :model:`WebhookEvent`, return it
      without re-processing (idempotent).
    * For unknown / unsupported event types create a :meth:`~WebhookEvent.Status.FAILED`
      row with an ``error_message`` — **no side effects** on Payment.
    * For known events look up one existing payment by
      ``provider=STRIPE`` + ``provider_payment_id``, apply the status transition,
      and persist :meth:`~WebhookEvent.Status.PROCESSED`.
    * When no matching Payment exists (e.g. missing payment) create a
      :meth:`~WebhookEvent.Status.FAILED` row with an ``error_message`` — **no side effects**.

    Raises
    ------
    ValueError
        If the event envelope is empty/invalid (caller should handle).
    """
    # --- Idempotency gate ---------------------------------------------------
    payload_dict: dict[str, Any] = {}
    try:
        payload_dict = json.loads(raw_payload.decode("utf-8", errors="replace")) if raw_payload.strip() else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass

    event, created = WebhookEvent.objects.get_or_create(
        provider=Payment.Provider.STRIPE,
        provider_event_id=provider_event_id,
        defaults={
            "event_type": event_type,
            "payload": payload_dict if isinstance(payload_dict, dict) else {"raw_size": len(raw_payload)},
            "status": WebhookEvent.Status.RECEIVED,
        },
    )
    if not created:
        return event

    # --- Dispatch to transition handler or fail gracefully --------------------
    new_status_value = VALID_EVENT_TRANSITIONS.get(event_type)
    if new_status_value is None:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = f"Unsupported event type: {event_type}"
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        return event

    _apply_payment_status_transition(event, new_status_value, payload_dict, event_type=event_type)
    return event


def _apply_payment_status_transition(
    event: WebhookEvent,
    new_status: str,
    payload: dict[str, Any],
    *,
    event_type: str | None = None,
) -> None:
    """Look up Payment by the event's provider correlation ID and transition it."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    data_object = data.get("object") if isinstance(data.get("object"), dict) else {}
    legacy_object = payload.get("object") if isinstance(payload.get("object"), dict) else {}
    provider_id: str | None = data_object.get("id") or legacy_object.get("id")
    is_checkout_event = (event_type or "").startswith("checkout.session.")
    lookup_field = "provider_checkout_session_id" if is_checkout_event else "provider_payment_id"

    if not provider_id:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = "PaymentIntent id missing from payload."
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        return

    payment = Payment.objects.select_for_update().filter(
        provider=Payment.Provider.STRIPE,
        **{lookup_field: provider_id},
    ).first()

    if not payment:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = f"No Payment found for {lookup_field}='{provider_id}'"
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        return

    # A Checkout Session can complete while its asynchronous payment is still
    # unpaid.  The signed event is not proof of funds; only the paid status is.
    payment_status = data_object.get("payment_status") or legacy_object.get("payment_status")
    if event_type in {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    } and payment_status != "paid":
        event.status = WebhookEvent.Status.FAILED
        event.error_message = "Checkout Session payment_status was not 'paid'."
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        return

    # Checkout Session events are correlated by session ID, but refunds must use
    # the PaymentIntent ID created for that session.  Stripe may only include
    # that ID once the session has been paid, so bind it before any reconciliation
    # side effect runs.
    checkout_payment_intent_id = data_object.get("payment_intent")
    if isinstance(checkout_payment_intent_id, dict):
        checkout_payment_intent_id = checkout_payment_intent_id.get("id")
    if (
        is_checkout_event
        and isinstance(checkout_payment_intent_id, str)
        and payment.provider_payment_id != checkout_payment_intent_id
    ):
        payment.provider_payment_id = checkout_payment_intent_id
        payment.save(update_fields=["provider_payment_id", "updated_at"])

    if payment.status == new_status:
        event.status = WebhookEvent.Status.PROCESSED
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "processed_at"])
        return

    allowed = _ALLOWED_TRANSITIONS.get(payment.status, frozenset())
    if new_status not in allowed:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = (
            f"Invalid state transition for Payment {payment.pk}: "
            f"{payment.status} -> {new_status}"
        )
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        return

    try:
        payment.status = new_status
        payment.save(update_fields=["status"])
    except Exception as exc:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = str(exc)
        event.save(update_fields=["status", "error_message"])
        raise  # re-raise so the transaction rolls back.

    event.status = WebhookEvent.Status.PROCESSED
    event.processed_at = timezone.now()

    if new_status == Payment.Status.SUCCEEDED:
        confirmation_error = _trigger_booking_confirmation(payment)
        if confirmation_error:
            # Late-payment scenario: payment succeeded but hold expired.
            # Create reconciliation case and initiate refund automatically.
            _handle_late_payment_failure(event, payment, confirmation_error)

    event.payload = payload if isinstance(payload, dict) else {"raw_size": len(event.payload)}
    event.save(update_fields=["status", "processed_at", "payload", "error_message"])


def _trigger_booking_confirmation(payment: Payment) -> str | None:
    """Wire confirm_paid_booking_hold() into the webhook when context_type is BOOKING.

    Returns an error message when payment succeeded but booking confirmation did
    not, allowing the webhook event to preserve explicit failure evidence.
    """
    if payment.context_type != Payment.ContextType.BOOKING or not payment.context_id:
        return None

    from apps.bookings.domain import (
        BookingConflictError,
        BookingNotFoundError,
        BookingStateError,
        BookingValidationError,
        confirm_paid_booking_hold,
    )

    try:
        confirm_paid_booking_hold(hold_id=payment.context_id, tenant_id=payment.tenant_id)
    except (BookingConflictError, BookingNotFoundError, BookingStateError, BookingValidationError) as exc:
        return (
            f"Booking confirmation after payment SUCCEEDED failed; "
            f"payment_id={payment.pk}; "
            f"context_type={payment.context_type}; "
            f"context_id={payment.context_id}; "
            f"{exc.__class__.__name__}: {exc}"
        )
    except Exception as exc:  # noqa: BLE001
        return (
            f"Booking confirmation after payment SUCCEEDED failed; "
            f"payment_id={payment.pk}; "
            f"context_type={payment.context_type}; "
            f"context_id={payment.context_id}; "
            f"{exc.__class__.__name__}: {exc}"
        )
    return None


def _handle_late_payment_failure(
    event: WebhookEvent,
    payment: Payment,
    confirmation_error: str,
) -> None:
    """Handle late-payment: create reconciliation case and initiate refund."""
    from apps.bookings.models import BookingHold
    from apps.payments.domain import create_refund_intent

    # Extract hold ID from context.
    hold_id = payment.context_id if payment.context_type == Payment.ContextType.BOOKING else None
    if hold_id is None:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = (
            f"Late-payment handling failed: no booking context_id on payment {payment.pk}"
        )
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        return

    # Check if hold is expired (the likely cause).  Reconciliation runs in a
    # savepoint so an FK race/missing hold cannot mark the outer webhook
    # transaction as broken before the FAILED evidence is persisted.
    try:
        with transaction.atomic():
            hold = BookingHold.objects.filter(
                pk=hold_id,
                tenant_id=payment.tenant_id,
            ).first()
            if hold and hold.status == BookingHold.Status.EXPIRED:
                reason = f"Hold expired: {confirmation_error}"
            else:
                reason = confirmation_error
            case, refund_intent = create_refund_intent(
                payment=payment,
                hold_id=hold_id,
                reason=reason,
            )
        event.status = WebhookEvent.Status.PROCESSED
        event.error_message = (
            f"Late-payment reconciliation initiated: case={case.pk}, "
            f"refund_intent={refund_intent.pk}. Original error: {confirmation_error}"
        )
    except IntegrityError as exc:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = (
            f"Late-payment reconciliation failed: database integrity error while "
            f"linking hold {hold_id}: {exc}. Payment {payment.pk} succeeded but "
            f"booking was not created. Original error: {confirmation_error}"
        )
    except Exception as exc:  # noqa: BLE001
        event.status = WebhookEvent.Status.FAILED
        event.error_message = (
            f"Late-payment reconciliation failed: {exc}. "
            f"Payment {payment.pk} succeeded but booking was not created. "
            f"Original error: {confirmation_error}"
        )

    event.processed_at = timezone.now()
    event.save(update_fields=["status", "error_message", "processed_at"])

__all__: list[str] = [
    "VALID_EVENT_TRANSITIONS",
    "WebhookConfigurationError",
    "WebhookError",
    "WebhookSignatureError",
    "consume_webhook_event",
    "is_webhook_secret_configured",
    "parse_stripe_event",
    "validate_webhook_signature",
]
