"""Durable Customer magic-link delivery and lease recovery tasks."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone
from kombu.exceptions import OperationalError

from apps.customers.delivery import MagicLinkDeliveryError, deliver_magic_link
from apps.customers.identity import (
    IdentityError,
    issue_magic_link_for_identity_with_generation,
)
from apps.customers.models import MagicLinkDeliveryIntent

logger = logging.getLogger(__name__)

LEASE_SECONDS = 30
MAX_DELIVERY_RETRIES = 3
RECOVERY_BATCH_SIZE = 100


def _backoff(attempt_count: int) -> timedelta:
    """Return a bounded retry delay without exposing provider details."""
    return timedelta(seconds=min(300, 2 ** max(0, attempt_count - 1)))


def claim_delivery_intent(
    intent_id: int, *, now=None
) -> uuid.UUID | None:
    """Atomically claim one due, current-generation PENDING intent.

    The row lock is held only for the conditional state transition.  SMTP is
    always performed after this transaction commits.
    """
    now = now or timezone.now()
    lease_id = uuid.uuid4()
    with transaction.atomic():
        intent = (
            MagicLinkDeliveryIntent.objects.select_for_update()
            .select_related("identity")
            .filter(pk=intent_id)
            .first()
        )
        if intent is None:
            return None
        if intent.status != MagicLinkDeliveryIntent.Status.PENDING:
            return None
        if intent.generation != intent.identity.magic_link_request_generation:
            MagicLinkDeliveryIntent.objects.filter(
                pk=intent.pk,
                status=MagicLinkDeliveryIntent.Status.PENDING,
            ).update(
                status=MagicLinkDeliveryIntent.Status.SUPERSEDED,
                retry_after=None,
                last_error=MagicLinkDeliveryIntent.ErrorCode.STALE_GENERATION,
                updated_at=now,
            )
            return None
        if intent.retry_after is not None and intent.retry_after > now:
            return None

        claimed = MagicLinkDeliveryIntent.objects.filter(
            pk=intent.pk,
            status=MagicLinkDeliveryIntent.Status.PENDING,
            generation=intent.identity.magic_link_request_generation,
        ).update(
            status=MagicLinkDeliveryIntent.Status.LEASE,
            lease_id=lease_id,
            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
            updated_at=now,
        )
        return lease_id if claimed == 1 else None


def finalize_delivery_intent(
    intent_id: int, lease_id: uuid.UUID, *, now=None
) -> bool:
    """Fence SMTP success to the exact live lease and current generation."""
    now = now or timezone.now()
    with transaction.atomic():
        intent = (
            MagicLinkDeliveryIntent.objects.select_for_update()
            .select_related("identity")
            .filter(pk=intent_id)
            .first()
        )
        if (
            intent is None
            or intent.status != MagicLinkDeliveryIntent.Status.LEASE
            or intent.lease_id != lease_id
            or intent.lease_expires_at is None
            or intent.lease_expires_at <= now
            or intent.generation != intent.identity.magic_link_request_generation
        ):
            return False
        changed = MagicLinkDeliveryIntent.objects.filter(
            pk=intent.pk,
            status=MagicLinkDeliveryIntent.Status.LEASE,
            lease_id=lease_id,
            lease_expires_at__gt=now,
            generation=intent.identity.magic_link_request_generation,
        ).update(
            status=MagicLinkDeliveryIntent.Status.DELIVERED,
            delivered_at=now,
            lease_id=None,
            lease_expires_at=None,
            retry_after=None,
            last_error=None,
            updated_at=now,
        )
        return changed == 1


def retry_delivery_intent(
    intent_id: int,
    lease_id: uuid.UUID,
    *,
    error_code: str = MagicLinkDeliveryIntent.ErrorCode.DELIVERY_UNAVAILABLE,
    now=None,
) -> bool:
    """Return a live lease to PENDING, or permanently fail on exhaustion."""
    now = now or timezone.now()
    if error_code not in {
        choice.value for choice in MagicLinkDeliveryIntent.ErrorCode
    }:
        error_code = MagicLinkDeliveryIntent.ErrorCode.DELIVERY_UNAVAILABLE
    with transaction.atomic():
        intent = (
            MagicLinkDeliveryIntent.objects.select_for_update()
            .filter(
                pk=intent_id,
                status=MagicLinkDeliveryIntent.Status.LEASE,
                lease_id=lease_id,
                lease_expires_at__gt=now,
            )
            .first()
        )
        if intent is None:
            return False
        next_attempt_count = intent.attempt_count + 1
        if error_code == MagicLinkDeliveryIntent.ErrorCode.INVALID_DELIVERY_CONFIGURATION:
            next_status = MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE
            retry_after = None
            stored_error = error_code
        elif next_attempt_count >= MAX_DELIVERY_RETRIES:
            next_status = MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE
            retry_after = None
            stored_error = MagicLinkDeliveryIntent.ErrorCode.RETRY_EXHAUSTED
        else:
            next_status = MagicLinkDeliveryIntent.Status.PENDING
            retry_after = now + _backoff(intent.attempt_count)
            stored_error = error_code
        changed = MagicLinkDeliveryIntent.objects.filter(
            pk=intent.pk,
            status=MagicLinkDeliveryIntent.Status.LEASE,
            lease_id=lease_id,
            lease_expires_at__gt=now,
        ).update(
            status=next_status,
            attempt_count=next_attempt_count,
            retry_after=retry_after,
            lease_id=None,
            lease_expires_at=None,
            last_error=stored_error,
            updated_at=now,
        )
        return changed == 1


def permanently_fail_delivery_intent(
    intent_id: int, lease_id: uuid.UUID | None = None, *, now=None
) -> bool:
    """Fence a leased intent into the immutable retry-exhausted state."""
    now = now or timezone.now()
    filters = {
        "pk": intent_id,
        "status": MagicLinkDeliveryIntent.Status.LEASE,
        "attempt_count__gte": MAX_DELIVERY_RETRIES,
    }
    if lease_id is not None:
        filters["lease_id"] = lease_id
    with transaction.atomic():
        changed = MagicLinkDeliveryIntent.objects.filter(**filters).update(
            status=MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE,
            retry_after=None,
            lease_id=None,
            lease_expires_at=None,
            last_error=MagicLinkDeliveryIntent.ErrorCode.RETRY_EXHAUSTED,
            updated_at=now,
        )
    return changed == 1


def recover_expired_delivery_leases(*, batch_size=RECOVERY_BATCH_SIZE, now=None) -> int:
    """Recover expired leases, preserving any future retry backoff."""
    now = now or timezone.now()
    recovered = 0
    with transaction.atomic():
        ids = list(
            MagicLinkDeliveryIntent.objects.select_for_update(skip_locked=True)
            .filter(
                status=MagicLinkDeliveryIntent.Status.LEASE,
                lease_expires_at__lt=now,
            )
            .order_by("lease_expires_at", "pk")
            .values_list("pk", flat=True)[:batch_size]
        )
        if ids:
            recovered = MagicLinkDeliveryIntent.objects.filter(
                pk__in=ids,
                status=MagicLinkDeliveryIntent.Status.LEASE,
                lease_expires_at__lt=now,
            ).update(
                status=MagicLinkDeliveryIntent.Status.PENDING,
                lease_id=None,
                lease_expires_at=None,
                updated_at=now,
            )
    return recovered


@shared_task(ignore_result=True)
def dispatch_magic_link(*, intent_id: int) -> None:
    """Claim, issue, and deliver one durable magic-link intent."""
    lease_id = claim_delivery_intent(intent_id)
    if lease_id is None:
        return
    intent = (
        MagicLinkDeliveryIntent.objects.select_related("identity__tenant")
        .filter(pk=intent_id, lease_id=lease_id)
        .first()
    )
    if intent is None:
        return

    try:
        issued = issue_magic_link_for_identity_with_generation(
            identity_id=intent.identity_id,
            tenant_id=intent.identity.tenant_id,
            expected_generation=intent.generation,
        )
        deliver_magic_link(
            email=intent.identity.normalized_email,
            tenant_slug=intent.identity.tenant.slug,
            code=issued.token_raw,
        )
    except IdentityError:
        # A newer acceptance fenced this work, or the identity disappeared.
        MagicLinkDeliveryIntent.objects.filter(
            pk=intent_id,
            status=MagicLinkDeliveryIntent.Status.LEASE,
            lease_id=lease_id,
        ).update(
            status=MagicLinkDeliveryIntent.Status.SUPERSEDED,
            retry_after=None,
            lease_id=None,
            lease_expires_at=None,
            last_error=MagicLinkDeliveryIntent.ErrorCode.STALE_GENERATION,
            updated_at=timezone.now(),
        )
    except MagicLinkDeliveryError as exc:
        # Provider detail is intentionally discarded.  Configuration failures
        # are terminal; ordinary delivery failures use bounded retry.
        text = str(exc).lower()
        reason = (
            MagicLinkDeliveryIntent.ErrorCode.INVALID_DELIVERY_CONFIGURATION
            if getattr(exc, "configuration_error", False)
            or "config" in text
            or "invalid" in text
            else MagicLinkDeliveryIntent.ErrorCode.DELIVERY_UNAVAILABLE
        )
        retry_delivery_intent(intent_id, lease_id, error_code=reason)
    else:
        finalize_delivery_intent(intent_id, lease_id)


@shared_task(ignore_result=True)
def sweep_magic_link_delivery_intents(*, batch_size=RECOVERY_BATCH_SIZE) -> int:
    """Recover bounded expired work and republish due intents.

    Publishing is deliberately not the ownership operation.  Duplicate
    publications are safe because the worker's conditional claim fences the
    second claimant.
    """
    recovered = recover_expired_delivery_leases(batch_size=batch_size)
    now = timezone.now()
    intent_ids = list(
        MagicLinkDeliveryIntent.objects.filter(
            status=MagicLinkDeliveryIntent.Status.PENDING,
        )
        .filter(retry_after__isnull=True) | MagicLinkDeliveryIntent.objects.filter(
            status=MagicLinkDeliveryIntent.Status.PENDING,
            retry_after__lte=now,
        )
    )
    for intent in intent_ids[:batch_size]:
        try:
            dispatch_magic_link.delay(intent_id=intent.pk)
        except OperationalError:
            logger.warning("Customer magic-link delivery queue is unavailable.")
    return recovered
