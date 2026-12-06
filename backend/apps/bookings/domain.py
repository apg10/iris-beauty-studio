"""Transactional hold and booking-conflict primitives for TASK-018C."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingPolicy,
    BookingService,
    BookingStatusHistory,
)
from apps.staff.models import StaffMember

BLOCKING_BOOKING_STATUSES = frozenset(
    {
        Booking.Status.AWAITING_PAYMENT,
        Booking.Status.CONFIRMED,
        Booking.Status.CHECKED_IN,
        Booking.Status.IN_SERVICE,
        Booking.Status.COMPLETED,
    }
)


class BookingDomainError(Exception):
    """Base error for booking domain operations."""


class BookingConflictError(BookingDomainError):
    """The requested staff interval is already occupied."""


class BookingValidationError(BookingDomainError):
    """The requested domain input is invalid or cross-tenant."""


class BookingStateError(BookingDomainError):
    """The requested hold state transition is not allowed."""


class BookingNotFoundError(BookingDomainError):
    """The requested hold is not visible in the supplied tenant scope."""


BOOKING_TRANSITIONS = {
    Booking.Status.CANCELLED: {
        Booking.Status.DRAFT,
        Booking.Status.AWAITING_PAYMENT,
        Booking.Status.CONFIRMED,
        Booking.Status.CHECKED_IN,
    },
    Booking.Status.CHECKED_IN: {Booking.Status.CONFIRMED},
    Booking.Status.IN_SERVICE: {Booking.Status.CHECKED_IN},
    Booking.Status.COMPLETED: {Booking.Status.IN_SERVICE},
    Booking.Status.NO_SHOW: {Booking.Status.CONFIRMED, Booking.Status.CHECKED_IN},
}


def _pk(value):
    return getattr(value, "pk", value)


def _validate_aware_window(start_at: datetime, end_at: datetime) -> None:
    if timezone.is_naive(start_at) or timezone.is_naive(end_at):
        raise BookingValidationError("Booking datetimes must include a timezone.")
    if end_at <= start_at:
        raise BookingValidationError("Booking end_at must be after start_at.")


def _validate_tenant_relation(tenant, value, field_name: str, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    if value is None or getattr(value, "tenant_id", None) != tenant.pk:
        raise BookingValidationError(f"{field_name} must belong to the booking tenant.")


def _booking_conflicts(
    *,
    tenant_id,
    staff_member_id,
    start_at: datetime,
    end_at: datetime,
    now: datetime,
    exclude_hold_id=None,
):
    bookings = Booking.objects.select_for_update().filter(
        tenant_id=tenant_id,
        staff_member_id=staff_member_id,
        status__in=BLOCKING_BOOKING_STATUSES,
        start_at__lt=end_at,
        end_at__gt=start_at,
    )
    hold_scope = BookingHold.objects.filter(
        tenant_id=tenant_id,
        staff_member_id=staff_member_id,
        start_at__lt=end_at,
        end_at__gt=start_at,
    )
    # Keep the row-locking queries free of an OR across a nullable booking
    # relation. PostgreSQL rejects FOR UPDATE when that shape produces an
    # outer join to Booking. A confirmed hold is blocking only when it has a
    # blocking booking; an unlinked confirmed hold is not a conflict.
    active_holds = hold_scope.select_for_update().filter(
        status=BookingHold.Status.ACTIVE,
        expires_at__gt=now,
    )
    confirmed_holds = hold_scope.select_for_update().filter(
        status=BookingHold.Status.CONFIRMED,
        booking_id__isnull=False,
        booking__status__in=BLOCKING_BOOKING_STATUSES,
    )
    if exclude_hold_id is not None:
        active_holds = active_holds.exclude(pk=exclude_hold_id)
        confirmed_holds = confirmed_holds.exclude(pk=exclude_hold_id)
    return bookings, active_holds, confirmed_holds


def _raise_if_conflict(**kwargs) -> None:
    bookings, active_holds, confirmed_holds = _booking_conflicts(**kwargs)
    if bookings.exists() or active_holds.exists() or confirmed_holds.exists():
        raise BookingConflictError("The requested staff interval is not available.")


def create_booking_hold(
    *,
    tenant,
    location,
    staff_member,
    service,
    start_at: datetime,
    end_at: datetime,
    expires_at: datetime | None = None,
    customer=None,
    now: datetime | None = None,
    availability_validator: Callable[[], bool] | None = None,
) -> BookingHold:
    """Create an ACTIVE hold after transactional staff/conflict revalidation.

    For customer holds the *expires_at* is optional — when omitted it is
    derived from the frozen quote's policy ``payment_timeout_minutes``.
    Customerless (legacy) holds still require *expires_at*.
    """
    now = now or timezone.now()
    _validate_aware_window(start_at, end_at)
    _validate_tenant_relation(tenant, location, "location")
    _validate_tenant_relation(tenant, staff_member, "staff_member")
    _validate_tenant_relation(tenant, service, "service")
    _validate_tenant_relation(tenant, customer, "customer", optional=True)
    if not location.is_active:
        raise BookingValidationError("Location is inactive.")
    if not staff_member.is_active or not staff_member.is_bookable:
        raise BookingValidationError("Staff member is not bookable.")
    if not service.is_active:
        raise BookingValidationError("Service is inactive.")

    # ---- customerless holds: expires_at is mandatory (legacy) --------------
    if customer is None and expires_at is None:
        raise BookingValidationError(
            "expires_at is required for customerless holds."
        )

    with transaction.atomic():
        try:
            StaffMember.objects.select_for_update().get(
                pk=staff_member.pk,
                tenant_id=tenant.pk,
                is_active=True,
                is_bookable=True,
            )
        except StaffMember.DoesNotExist as exc:
            raise BookingValidationError("Staff member is not bookable.") from exc

        if availability_validator is not None and not availability_validator():
            raise BookingConflictError("Selected slot is not available.")

        _raise_if_conflict(
            tenant_id=tenant.pk,
            staff_member_id=staff_member.pk,
            start_at=start_at,
            end_at=end_at,
            now=now,
        )

        # ---- compute frozen quote & derive expiry for customer holds -------
        hold_expires_at: datetime = expires_at  # type: ignore[assignment]
        quote_snapshot: dict | None = None

        if customer is not None:
            quote = compute_booking_hold_quote(tenant=tenant, service=service)
            quote_snapshot = {
                "service_name_snapshot": quote.service_name_snapshot,
                "service_price_snapshot": quote.service_price_snapshot,
                "duration_minutes_snapshot": quote.duration_minutes_snapshot,
                "buffer_before_minutes_snapshot": quote.buffer_before_minutes_snapshot,
                "buffer_after_minutes_snapshot": quote.buffer_after_minutes_snapshot,
                "currency": quote.currency,
                "subtotal_amount": quote.subtotal_amount,
                "due_now_amount": quote.due_now_amount,
                "remaining_amount": quote.remaining_amount,
                "booking_policy_snapshot": quote.booking_policy_snapshot,
            }
            if expires_at is None:
                timeout_minutes = quote.booking_policy_snapshot.get(
                    "payment_timeout_minutes", 1440
                )
                hold_expires_at = now + timedelta(minutes=timeout_minutes)

        # ---- validate derived / supplied expiry ----------------------------
        if timezone.is_naive(hold_expires_at) or hold_expires_at <= now:
            raise BookingValidationError("expires_at must be timezone-aware and in the future.")

        hold = BookingHold(
            tenant=tenant,
            location=location,
            customer=customer,
            staff_member=staff_member,
            service=service,
            start_at=start_at,
            end_at=end_at,
            expires_at=hold_expires_at,
        )

        # ---- persist frozen quote for customer holds -----------------------
        if quote_snapshot is not None:
            hold.service_name_snapshot = quote_snapshot["service_name_snapshot"]
            hold.service_price_snapshot = quote_snapshot["service_price_snapshot"]
            hold.duration_minutes_snapshot = quote_snapshot["duration_minutes_snapshot"]
            hold.buffer_before_minutes_snapshot = quote_snapshot["buffer_before_minutes_snapshot"]
            hold.buffer_after_minutes_snapshot = quote_snapshot["buffer_after_minutes_snapshot"]
            hold.currency = quote_snapshot["currency"]
            hold.subtotal_amount = quote_snapshot["subtotal_amount"]
            hold.due_now_amount = quote_snapshot["due_now_amount"]
            hold.remaining_amount = quote_snapshot["remaining_amount"]
            hold.booking_policy_snapshot = quote_snapshot["booking_policy_snapshot"]

        hold.full_clean()
        hold.save()
        return hold


def expire_active_holds(
    *,
    now: datetime | None = None,
    tenant_id=None,
    batch_size: int = 100,
) -> int:
    """Mark only expired ACTIVE holds as EXPIRED and return the row count.

    Bounded to *batch_size* rows per invocation so that concurrent workers do
    not contend on large tables.  Uses ``select_for_update(skip_locked=True)``
    with deterministic primary-key ordering so workers process disjoint subsets
    of the candidate set.

    Args:
        now: Current time used for expiry comparison.
        tenant_id: Optional tenant scope filter.
        batch_size: Maximum rows to expire (must be >= 1; default 100).

    Returns:
        The number of holds that were actually expired.

    Raises:
        BookingValidationError: *now* is naive or *batch_size* < 1.
    """
    if batch_size < 1:
        raise BookingValidationError("batch_size must be at least 1.")

    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")

    base_qs = BookingHold.objects.filter(
        status=BookingHold.Status.ACTIVE,
        expires_at__lte=now,
    )
    if tenant_id is not None:
        base_qs = base_qs.filter(tenant_id=_pk(tenant_id))

    with transaction.atomic():
        candidate_pks = list(
            base_qs.select_for_update(skip_locked=True)
            .order_by("pk")[:batch_size]
            .values_list("pk", flat=True)
        )
        return BookingHold.objects.filter(
            pk__in=candidate_pks,
            status=BookingHold.Status.ACTIVE,
            expires_at__lte=now,
        ).update(status=BookingHold.Status.EXPIRED)


def release_booking_hold(*, hold_id, tenant_id) -> BookingHold:
    """Release an ACTIVE hold in the caller's tenant scope."""
    with transaction.atomic():
        hold = (
            BookingHold.objects.select_for_update()
            .filter(pk=hold_id, tenant_id=_pk(tenant_id))
            .first()
        )
        if hold is None:
            raise BookingNotFoundError("Booking hold was not found.")
        if hold.status != BookingHold.Status.ACTIVE:
            raise BookingStateError("Only ACTIVE holds can be released.")
        hold.status = BookingHold.Status.RELEASED
        hold.save(update_fields=["status"])
        return hold


def confirm_booking_hold(*, hold_id, tenant_id, booking, now: datetime | None = None) -> BookingHold:
    """Attach an ACTIVE hold to an already-confirmed booking.

    Payment confirmation and Booking status transitions are intentionally outside
    this primitive; callers must provide the resulting valid Booking explicitly.
    """
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")

    with transaction.atomic():
        hold = (
            BookingHold.objects.select_for_update()
            .filter(pk=hold_id, tenant_id=_pk(tenant_id))
            .first()
        )
        if hold is None:
            raise BookingNotFoundError("Booking hold was not found.")
        if hold.status != BookingHold.Status.ACTIVE:
            raise BookingStateError("Only ACTIVE holds can be confirmed.")
        if hold.expires_at <= now:
            hold.status = BookingHold.Status.EXPIRED
            hold.save(update_fields=["status"])
            raise BookingStateError("Expired holds cannot be confirmed.")
        if booking is None or booking.tenant_id != hold.tenant_id:
            raise BookingValidationError("Booking must belong to the hold tenant.")
        try:
            booking = Booking.objects.select_for_update().get(
                pk=booking.pk,
                tenant_id=hold.tenant_id,
            )
        except Booking.DoesNotExist as exc:
            raise BookingValidationError("Booking must belong to the hold tenant.") from exc
        if booking.status != Booking.Status.CONFIRMED:
            raise BookingStateError("Hold confirmation requires an already-confirmed booking.")
        if booking.customer_id != hold.customer_id:
            raise BookingValidationError("Booking customer does not match the hold customer.")
        if (
            booking.location_id != hold.location_id
            or booking.staff_member_id != hold.staff_member_id
        ):
            raise BookingValidationError("Booking does not match the held staff/location.")
        booking_service_ids = list(booking.services.values_list("service_id", flat=True))
        if booking_service_ids != [hold.service_id]:
            raise BookingValidationError("Booking does not contain the held service.")
        booking_line = booking.services.get(service_id=hold.service_id)
        expected_hold_start = booking.start_at - timedelta(
            minutes=booking_line.buffer_before_minutes_snapshot
        )
        expected_hold_end = booking.end_at + timedelta(
            minutes=booking_line.buffer_after_minutes_snapshot
        )
        if hold.start_at != expected_hold_start or hold.end_at != expected_hold_end:
            raise BookingValidationError("Booking does not match the held occupied interval.")
        hold.booking = booking
        hold.status = BookingHold.Status.CONFIRMED
        hold.save(update_fields=["booking", "status"])
        return hold


def transition_booking_status(
    *,
    booking_id,
    tenant_id,
    to_status: str,
    changed_by_user=None,
    reason: str = "",
    now: datetime | None = None,
) -> Booking:
    """Apply a guarded backend-owned booking status transition and append history."""
    now = now or timezone.now()
    if timezone.is_naive(now):
        raise BookingValidationError("now must include a timezone.")
    if to_status not in BOOKING_TRANSITIONS:
        raise BookingValidationError("Unsupported booking transition.")

    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .filter(pk=booking_id, tenant_id=_pk(tenant_id))
            .first()
        )
        if booking is None:
            raise BookingNotFoundError("Booking was not found.")
        from_status = booking.status
        if from_status not in BOOKING_TRANSITIONS[to_status]:
            raise BookingStateError(f"Cannot transition booking from {from_status} to {to_status}.")
        if to_status == Booking.Status.NO_SHOW and now < booking.start_at:
            raise BookingStateError("No-show cannot be marked before booking start_at.")

        booking.status = to_status
        update_fields = ["status", "updated_at"]
        cleaned_reason = (reason or "").strip()
        if to_status == Booking.Status.CANCELLED:
            booking.cancellation_reason = cleaned_reason
            update_fields.append("cancellation_reason")
        elif to_status == Booking.Status.NO_SHOW:
            booking.no_show_reason = cleaned_reason
            update_fields.append("no_show_reason")
        booking.save(update_fields=update_fields)

        from apps.bookings.models import BookingStatusHistory

        BookingStatusHistory.objects.create(
            booking=booking,
            from_status=from_status,
            to_status=to_status,
            changed_by_user=changed_by_user,
            reason=cleaned_reason,
        )
        return booking


logger = logging.getLogger(__name__)


def confirm_paid_booking_hold(*, hold_id, tenant_id) -> Booking:
    """Confirm an eligible ACTIVE, non-expired BookingHold after its linked Payment is SUCCEEDED.

    Returns the confirmed Booking.  When called again on a hold that is already
    CONFIRMED with an existing booking reference, returns the existing booking (idempotent).

    Raises:
        BookingNotFoundError     - hold or payment FK not found in tenant scope.
        BookingStateError        - active-tenancy / expired / non-SUCCEEDED checks fail.
        BookingValidationError   - cross-tenant hold inputs / context mismatch.
        BookingConflictError     - slot became unavailable during the transaction.
    """
    from apps.payments.models import Payment as PaymentModel

    tenant_pk = _pk(tenant_id)

    # 0 - Load hold outside atomic to check expiry first (expiry save must survive on rejection).
    hold = BookingHold.objects.filter(pk=hold_id, tenant_id=tenant_pk).first()
    if hold is None:
        raise BookingNotFoundError("Booking hold was not found in the given tenant scope.")

    now = timezone.now()

    # 0a - Idempotency gate first (before ACTIVE/expired checks).
    if hold.booking_id is not None and hold.status == BookingHold.Status.CONFIRMED:
        existing_booking = Booking.objects.filter(pk=hold.booking_id, tenant_id=tenant_pk).first()
        if existing_booking is not None:
            logger.info(
                "Idempotent paid confirm: hold=%s booking=%s",
                hold_id,
                existing_booking.pk,
            )
            return existing_booking

    # 0b - Must be ACTIVE.
    if hold.status != BookingHold.Status.ACTIVE:
        raise BookingStateError("Only ACTIVE holds can be confirmed via payment.")

    # 0c - Must not be expired (also persist expiry).
    if hold.expires_at <= now:
        # Do not save the stale pre-lock instance: a concurrent webhook may
        # have confirmed the hold between the read and this expiry check.
        BookingHold.objects.filter(
            pk=hold.pk,
            tenant_id=tenant_pk,
            status=BookingHold.Status.ACTIVE,
            expires_at__lte=now,
        ).update(status=BookingHold.Status.EXPIRED)
        raise BookingStateError("Expired holds cannot be confirmed via payment.")

    with transaction.atomic():
        # 2 - Re-load hold under row lock (may have been mutated between pre-check and here).
        hold = (
            BookingHold.objects.select_for_update()
            .filter(pk=hold_id, tenant_id=tenant_pk)
            .first()
        )
        if hold is None:
            raise BookingNotFoundError(
                "Booking hold was not found in the given tenant scope."
            )

        # 2a - Re-validate still ACTIVE (race guard).
        if hold.status != BookingHold.Status.ACTIVE:
            raise BookingStateError("Only ACTIVE holds can be confirmed via payment.")

        # The first expiry check is only an inexpensive fast path.  A hold can
        # cross its expiry boundary while waiting for this row lock, so expiry
        # must be checked again while the locked row is authoritative.
        locked_now = timezone.now()
        if hold.expires_at <= locked_now:
            hold.status = BookingHold.Status.EXPIRED
            hold.save(update_fields=["status"])
            raise BookingStateError("Expired holds cannot be confirmed via payment.")

        # 5 - Must have a linked Payment.
        if not hold.payment_id:
            raise BookingValidationError("Hold does not have a linked Payment.")

        payment = (
            PaymentModel.objects.select_for_update()
            .filter(pk=hold.payment_id, tenant_id=tenant_pk)
            .first()
        )
        if payment is None:
            raise BookingNotFoundError(
                "Linked Payment was not found in the given tenant scope."
            )

        # 6 - Same-tenant already guaranteed by the queryset filter above.
        #     context_type must be BOOKING and context_id must reference this hold.
        if payment.context_type != PaymentModel.ContextType.BOOKING:
            raise BookingValidationError(
                "Payment context_type must be BOOKING to confirm a booking hold."
            )

        if payment.context_id != hold.pk:
            raise BookingValidationError(
                "Payment context_id must reference this hold."
            )

        # 7 - Payment must be SUCCEEDED.
        if payment.status != PaymentModel.Status.SUCCEEDED:
            raise BookingStateError(
                f"Payment status is {payment.status!r}, expected SUCCEEDED."
            )

        try:
            StaffMember.objects.select_for_update().get(
                pk=hold.staff_member_id,
                tenant_id=tenant_pk,
                is_active=True,
                is_bookable=True,
            )
        except StaffMember.DoesNotExist as exc:
            raise BookingValidationError("Staff member is not bookable.") from exc

        # 8 - Re-validate booking conflicts transactionally (before creating anything).
        _raise_if_conflict(
            tenant_id=tenant_pk,
            staff_member_id=hold.staff_member_id,
            start_at=hold.start_at,
            end_at=hold.end_at,
            now=locked_now,
            exclude_hold_id=hold.pk,
        )

        # 9 - Build Booking exclusively from the immutable hold quote when it
        # exists.  Legacy operator holds predate quote snapshots and retain the
        # service fallback for backwards compatibility.
        service = hold.service
        service_price = _coerce_decimal(
            hold.subtotal_amount
            if hold.subtotal_amount is not None
            else hold.service_price_snapshot
            if hold.service_price_snapshot is not None
            else service.price
        )
        deposit_paid = _coerce_decimal(payment.amount)
        if deposit_paid > service_price:
            raise BookingValidationError("Payment amount cannot exceed the booking subtotal.")
        due_now = _coerce_decimal(
            hold.due_now_amount if hold.due_now_amount is not None else deposit_paid
        )
        if hold.due_now_amount is not None and deposit_paid != due_now:
            raise BookingValidationError("Payment amount does not match the frozen booking quote.")
        remaining = _coerce_decimal(
            hold.remaining_amount
            if hold.remaining_amount is not None
            else service_price - deposit_paid
        )

        buf_before = _coerce_int(
            hold.buffer_before_minutes_snapshot
            if hold.buffer_before_minutes_snapshot is not None
            else getattr(service, "buffer_before_minutes", 0)
        )
        buf_after = _coerce_int(
            hold.buffer_after_minutes_snapshot
            if hold.buffer_after_minutes_snapshot is not None
            else getattr(service, "buffer_after_minutes", 0)
        )
        service_duration = _coerce_int(
            hold.duration_minutes_snapshot
            if hold.duration_minutes_snapshot is not None
            else service.duration_minutes
        )
        service_name = hold.service_name_snapshot or str(service.name)
        visible_start = hold.start_at + timedelta(minutes=buf_before)
        visible_end = hold.end_at - timedelta(minutes=buf_after)
        if visible_end <= visible_start:
            raise BookingValidationError("Held interval cannot produce a valid booking window.")

        booking = Booking(
            tenant=hold.tenant,
            location=hold.location,
            customer=hold.customer,
            staff_member=hold.staff_member,
            status=Booking.Status.CONFIRMED,
            start_at=visible_start,
            end_at=visible_end,
            total_duration_minutes=service_duration,
            subtotal_amount=service_price,
            deposit_required_amount=due_now,
            deposit_paid_amount=deposit_paid,
            remaining_amount=remaining,
            currency=(hold.currency or payment.currency or "USD").upper(),
            booking_policy_snapshot=hold.booking_policy_snapshot or {"source": "paid_booking_hold"},
            created_by_type=(
                Booking.CreatedByType.CUSTOMER
                if hold.customer_id is not None
                else Booking.CreatedByType.ADMIN
            ),
        )
        booking.full_clean()
        booking.save()

        # 10 - Create BookingService snapshot from hold.service.
        BookingService.objects.create(
            booking=booking,
            service=service,
            service_name_snapshot=service_name,
            price_snapshot=service_price,
            duration_minutes_snapshot=service_duration,
            buffer_before_minutes_snapshot=buf_before,
            buffer_after_minutes_snapshot=buf_after,
        )

        # 11 - Append BookingStatusHistory.
        BookingStatusHistory.objects.create(
            booking=booking,
            from_status=None,
            to_status=Booking.Status.CONFIRMED,
            changed_by_user=None,
            reason="Payment succeeded for linked hold.",
        )

        # 12 - Mark BookingHold CONFIRMED with booking reference.
        hold.booking = booking
        hold.status = BookingHold.Status.CONFIRMED
        hold.save(update_fields=["booking", "status"])

        return booking


# -- helpers -------------------------------------------------------------------


def _coerce_decimal(value) -> Decimal:
    if value is None:
        return Decimal("0.00")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001  # pragma: no cover
        return Decimal("0.00")


def _coerce_int(value) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):  # pragma: no cover
        return 0


# -- frozen hold quote -------------------------------------------------------


@dataclass(frozen=True)
class BookingHoldQuote:
    """Immutable snapshot of a BookingHold quote.

    All monetary values use ``Decimal`` for deterministic rounding behaviour.
    The dataclass is ``frozen=True`` so the caller cannot mutate the result
    after it returns — this matches the "frozen quote" contract in the PDF.
    """

    service_name_snapshot: str
    service_price_snapshot: Decimal
    duration_minutes_snapshot: int
    buffer_before_minutes_snapshot: int
    buffer_after_minutes_snapshot: int
    currency: str
    subtotal_amount: Decimal
    due_now_amount: Decimal
    remaining_amount: Decimal
    booking_policy_snapshot: dict


def compute_booking_hold_quote(
    *,
    tenant,
    service,
) -> BookingHoldQuote:
    """Compute an immutable frozen quote for a *BookingHold*.

    The function resolves the effective policy (service-specific first, then
    tenant default), derives deposit values from ``deposit_type``, and returns
    a complete, non-mutable snapshot.

    Raises:
        BookingValidationError:
            - *tenant* or *service* is ``None`` / cross-tenant.
            - No effective policy is found for the service.
    """
    tenant_pk = _pk(tenant)

    # ---- validate inputs ----------------------------------------------------
    if tenant is None:
        raise BookingValidationError("tenant must be provided.")

    if service is None:
        raise BookingValidationError("service must be provided.")
    if getattr(service, "tenant_id", None) != tenant_pk:
        raise BookingValidationError("service must belong to the booking tenant.")

    # ---- resolve effective policy -------------------------------------------
    policy = None
    service_policy_id = getattr(service, "booking_policy_id", None)

    if service_policy_id is not None:
        # Service declares a specific policy FK; load it and verify tenant.
        declared = (
            BookingPolicy.objects.filter(pk=service_policy_id, tenant_id=tenant_pk)
            .first()
        )
        if declared is None:
            raise BookingValidationError(
                "Declared service booking policy is missing or cross-tenant."
            )
        policy = declared
    else:
        # No declared FK — fall back to tenant default.
        policy = (
            BookingPolicy.objects.filter(
                tenant_id=tenant_pk, is_default=True
            )
            .order_by("pk")
            .first()
        )

    if policy is None:
        raise BookingValidationError(
            "No effective booking policy found for this service."
        )

    # ---- derive financials --------------------------------------------------
    subtotal = _coerce_decimal(service.price)
    currency = service.currency.upper() if service.currency else "USD"
    deposit_type = getattr(policy, "deposit_type", None) or BookingPolicy.DepositType.NONE
    deposit_value = _coerce_decimal(getattr(policy, "deposit_value", Decimal("0.00")))

    if deposit_type == BookingPolicy.DepositType.NONE:
        due_now = Decimal("0.00")
    elif deposit_type == BookingPolicy.DepositType.FULL:
        due_now = subtotal
    elif deposit_type == BookingPolicy.DepositType.FIXED:
        due_now = min(subtotal, deposit_value)
    elif deposit_type == BookingPolicy.DepositType.PERCENTAGE:
        raw = (subtotal * deposit_value / Decimal(100)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        due_now = min(raw, subtotal)
    else:
        raise BookingValidationError(
            f"Unknown deposit_type {deposit_type!r} on policy {policy.pk}."
        )

    remaining = subtotal - due_now

    # ---- build snapshot -----------------------------------------------------
    booking_policy_snapshot = {
        "source": (
            "service_policy" if service_policy_id is not None else "tenant_default"
        ),
        "policy_id": int(policy.pk),
        "deposit_type": str(deposit_type),
        "deposit_value": f"{deposit_value:.2f}",
        "payment_timeout_minutes": int(getattr(policy, "payment_timeout_minutes", 1440)),
    }

    return BookingHoldQuote(
        service_name_snapshot=str(service.name),
        service_price_snapshot=_coerce_decimal(service.price),
        duration_minutes_snapshot=_coerce_int(service.duration_minutes),
        buffer_before_minutes_snapshot=_coerce_int(service.buffer_before_minutes),
        buffer_after_minutes_snapshot=_coerce_int(service.buffer_after_minutes),
        currency=currency,
        subtotal_amount=subtotal,
        due_now_amount=due_now,
        remaining_amount=remaining,
        booking_policy_snapshot=booking_policy_snapshot,
    )
