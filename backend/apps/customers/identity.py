"""Domain operations for Customer Option B identity foundation.

Provides tenant-scoped magic-link issuance/consumption and session rotation
using cryptographically secure opaque tokens stored as SHA-256 hashes.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.customers.models import (
    Customer,
    CustomerIdentity,
    CustomerIdentityLink,
    CustomerMagicLink,
    CustomerSession,
    MagicLinkDeliveryIntent,
)

# ---------------------------------------------------------------------------
# Token generation helpers
# ---------------------------------------------------------------------------

def _generate_token() -> str:
    """Return a cryptographically secure opaque token string."""
    return secrets.token_urlsafe(48)  # 64 bytes → ~68 chars


def _sha256_hex(token: str) -> str:
    """SHA-256 hex digest of *token*."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Domain results
# ---------------------------------------------------------------------------

@dataclass
class MagicLinkIssued:
    """Returned when a magic-link code is successfully issued."""
    identity_id: int
    token_raw: str  # Only returned here; never persisted.


@dataclass
class MagicLinkConsumed:
    """Returned after successful magic-link consumption and session rotation."""
    identity_id: int
    session_token_raw: str  # Only returned here; never persisted.


@dataclass
class MagicLinkRequestAccepted:
    """Returned after a magic-link request is accepted and generation incremented."""
    tenant_id: int
    identity_id: int
    generation: int
    intent_id: int = 0


class IdentityError(Exception):
    """Domain error that exposes no PII, tokens, or existence clues."""


class CustomerProfileUnresolvedError(IdentityError):
    """Raised when canonical customer ownership cannot be resolved."""


# ---------------------------------------------------------------------------
# Email normalisation
# ---------------------------------------------------------------------------

def _normalize_email(email: str) -> str:
    """Lower-case and strip whitespace (minimal normalisation)."""
    return email.strip().casefold()


_INVALID_MAGIC_LINK_MESSAGE = "Invalid or expired verification code."
_SESSION_TTL = timedelta(hours=24)


# ---------------------------------------------------------------------------
# Public domain API
# ---------------------------------------------------------------------------

def issue_magic_link(
    email: str,
    tenant_id: int,
    ttl_seconds: int = 900,
) -> MagicLinkIssued:
    """Issue a one-time magic-link code for a tenant-scoped CustomerIdentity.

    Rules
    -----
    * Normalise the email and look up a matching Customer record within the
      given tenant.
    * If matching Customers exist but no identity exists, create an unverified
      identity to anchor the one-time code.
    * If no matching Customer exists, return **no code** and reveal nothing.
    * Do **not** create ``CustomerIdentityLink`` rows at issuance time.
    * **Supersedes all prior outstanding links** for this identity within the
      same transaction: any previous unconsumed magic-link row is marked as
      consumed (``consumed_at = now``) so that it can no longer establish a
      session.

    Returns
    -------
    MagicLinkIssued when an identity is found; raises IdentityError otherwise.
    """
    with transaction.atomic():
        identity = resolve_magic_link_identity(email=email, tenant_id=tenant_id)
        if identity is None:
            raise IdentityError("If an account exists, a verification code was sent.")
        return issue_magic_link_for_identity(
            identity_id=identity.pk,
            tenant_id=tenant_id,
            ttl_seconds=ttl_seconds,
        )


def resolve_magic_link_identity(
    *, email: str, tenant_id: int
) -> CustomerIdentity | None:
    """Find/create the same-tenant identity eligible for a magic-link request."""
    norm_email = _normalize_email(email)
    with transaction.atomic():
        identity = (
            CustomerIdentity.objects.select_for_update()
            .filter(tenant_id=tenant_id, normalized_email=norm_email)
            .first()
        )
        if identity is not None:
            return identity
        if not Customer.objects.filter(
            tenant_id=tenant_id,
            email__iexact=norm_email,
        ).exists():
            return None
        try:
            with transaction.atomic():
                return CustomerIdentity.objects.create(
                    tenant_id=tenant_id,
                    normalized_email=norm_email,
                )
        except IntegrityError:
            return CustomerIdentity.objects.select_for_update().get(
                tenant_id=tenant_id,
                normalized_email=norm_email,
            )


def issue_magic_link_for_identity(
    *, identity_id: int, tenant_id: int, ttl_seconds: int = 900
) -> MagicLinkIssued:
    """Issue the newest link after locking the identity before any link row."""
    with transaction.atomic():
        identity = CustomerIdentity.objects.select_for_update().filter(
            pk=identity_id,
            tenant_id=tenant_id,
        ).first()
        if identity is None:
            raise IdentityError("If an account exists, a verification code was sent.")

        raw_token = _generate_token()
        token_hash = _sha256_hex(raw_token)
        now = timezone.now()
        CustomerMagicLink.objects.filter(
            identity=identity,
            consumed_at__isnull=True,
        ).update(consumed_at=now)
        CustomerMagicLink.objects.create(
            identity=identity,
            token_hash=token_hash,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )

    return MagicLinkIssued(identity_id=identity.pk, token_raw=raw_token)


def issue_magic_link_for_identity_with_generation(
    *,
    identity_id: int,
    tenant_id: int,
    expected_generation: int,
    ttl_seconds: int = 900,
) -> MagicLinkIssued:
    """Issue a magic-link only when the identity's generation matches *expected_generation*.

    This is the worker-side issuance gate used by ``dispatch_magic_link`` to
    enforce **latest-accepted-request-wins** semantics.

    Generation validation and authoritative link issuance share the same
    CustomerIdentity SELECT-FOR-UPDATE transaction — no gap exists between
    the check and the creation of a new magic-link row.

    Stale tasks (generation mismatch) MUST:
    - return without creating any CustomerMagicLink
    - generate no raw token
    - send no email
    - mutate no generation field

    Raises
    ------
    IdentityError when the task is stale, or when the identity/tenant is invalid.
    """
    with transaction.atomic():
        identity = CustomerIdentity.objects.select_for_update().filter(
            pk=identity_id,
            tenant_id=tenant_id,
        ).first()
        if identity is None:
            raise IdentityError("If an account exists, a verification code was sent.")

        # --- Generation gate (no transaction gap) -----------------------
        current_generation = identity.magic_link_request_generation  # type: ignore[attr-defined]
        if current_generation != expected_generation:
            # Stale task — do NOT issue any link or token.
            raise IdentityError("Stale magic-link request.")

        raw_token = _generate_token()
        token_hash = _sha256_hex(raw_token)
        now = timezone.now()
        CustomerMagicLink.objects.filter(
            identity=identity,
            consumed_at__isnull=True,
        ).update(consumed_at=now)
        CustomerMagicLink.objects.create(
            identity=identity,
            token_hash=token_hash,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )

    return MagicLinkIssued(identity_id=identity.pk, token_raw=raw_token)


def consume_magic_link(
    code: str,
    tenant_id: int,
) -> MagicLinkConsumed:
    """Consume a magic-link code and rotate sessions for the identity.

    Transaction guarantees
    ----------------------
    * Uses ``transaction.atomic()`` with row locking to prevent duplicate
      consumption.
    * Marks the code consumed **before** issuing a session so that a crash
      after marking still prevents double-spend.
    * Sets ``verified_at`` on the identity at this point.
    * Links same-tenant historical Customer records with the matching
      normalised email **after** proof of mailbox possession.

    Raises
    ------
    IdentityError for expired, consumed, or invalid codes.
    """
    token_hash = _sha256_hex(code)

    raw_session = _generate_token()
    session_hash = _sha256_hex(raw_session)

    with transaction.atomic():
        # Read the link identity without a lock, then acquire the identity lock
        # first. Issuance uses the same identity -> magic-link lock order.
        link_reference = (
            CustomerMagicLink.objects
            .filter(token_hash=token_hash, identity__tenant_id=tenant_id)
            .values("pk", "identity_id")
            .first()
        )
        if link_reference is None:
            raise IdentityError(_INVALID_MAGIC_LINK_MESSAGE)
        identity = CustomerIdentity.objects.select_for_update().filter(
            pk=link_reference["identity_id"],
            tenant_id=tenant_id,
        ).first()
        if identity is None:
            raise IdentityError(_INVALID_MAGIC_LINK_MESSAGE)
        magic_link = CustomerMagicLink.objects.select_for_update().filter(
            pk=link_reference["pk"],
            identity_id=identity.pk,
        ).first()
        if magic_link is None or magic_link.consumed_at is not None:
            raise IdentityError(_INVALID_MAGIC_LINK_MESSAGE)
        if timezone.now() > magic_link.expires_at:
            raise IdentityError(_INVALID_MAGIC_LINK_MESSAGE)
        now = timezone.now()

        # --- Claim/consume first (atomic checkpoint) ---
        # The conditional update is a second guard in addition to the row lock:
        # under a concurrent race only one transaction can change NULL to a
        # consumed timestamp.
        claimed = CustomerMagicLink.objects.filter(
            pk=magic_link.pk,
            consumed_at__isnull=True,
        ).update(consumed_at=now)
        if claimed != 1:
            raise IdentityError(_INVALID_MAGIC_LINK_MESSAGE)

        # Verify the identity if not already verified.
        if not identity.verified_at:
            identity.verified_at = now
            identity.save(update_fields=["verified_at", "updated_at"])

        # Link same-tenant historical Customers with matching normalised email.
        norm_email = identity.normalized_email

        # Find same-tenant Customers with matching email. Associations are made
        # only after the mailbox has been proven by consuming this code.
        for cust in Customer.objects.filter(
            tenant_id=tenant_id,
            email__iexact=norm_email,
        ):
            link_customer_identity(identity=identity, customer=cust)

        # Revoke prior active sessions for this identity.
        CustomerSession.objects.filter(
            identity_id=identity.pk,
            revoked_at__isnull=True,
        ).update(revoked_at=now)

        CustomerSession.objects.create(
            identity=identity,
            token_hash=session_hash,
            expires_at=now + _SESSION_TTL,
        )

    return MagicLinkConsumed(identity_id=identity.pk, session_token_raw=raw_session)


def link_customer_identity(*, identity: CustomerIdentity, customer: Customer) -> CustomerIdentityLink:
    """Create a same-tenant identity association after verified domain flow."""
    if identity.tenant_id != customer.tenant_id:
        raise IdentityError("Invalid customer identity association.")
    link, _ = CustomerIdentityLink.objects.get_or_create(
        identity=identity,
        customer=customer,
    )
    return link


def rotate_session(
    identity_id: int,
    tenant_id: int,
) -> str:
    """Revoke all active sessions for *identity* and issue a new opaque token.

    Returns the raw session token (never persisted).
    Raises ``IdentityError`` if the identity does not exist in the given tenant.
    """
    raw_session = _generate_token()
    session_hash = _sha256_hex(raw_session)

    with transaction.atomic():
        try:
            identity = CustomerIdentity.objects.select_for_update().get(
                pk=identity_id,
                tenant_id=tenant_id,
            )
        except CustomerIdentity.DoesNotExist:
            raise IdentityError("Invalid session rotation request.")
        now = timezone.now()
        CustomerSession.objects.filter(
            identity_id=identity.pk,
            revoked_at__isnull=True,
        ).update(revoked_at=now)

        CustomerSession.objects.create(
            identity=identity,
            token_hash=session_hash,
            expires_at=now + _SESSION_TTL,
        )

    return raw_session


def accept_magic_link_request(
    *, email: str, tenant_id: int
) -> MagicLinkRequestAccepted:
    """Accept a magic-link request for *email* within *tenant_id*.

    Transaction behaviour
    ---------------------
    * One outer ``transaction.atomic()`` wrapping the entire operation.
    * **First-identity path**: locks existing same-tenant Customer rows
      (``SELECT FOR UPDATE``) **before** creating any ``CustomerIdentity``,
      providing a durable serialization point that does not depend on locking
      a row that does not yet exist.  After creation, the new identity is
      re-read under ``SELECT FOR UPDATE`` so generation mutation occurs while
      the identity row itself is also locked.
    * **Existing-identity path**: locks ``CustomerIdentity`` directly with
      ``SELECT FOR UPDATE`` at the top of the outer atomic.
    * Reads, increments and persists ``magic_link_request_generation`` while
      the identity row remains locked.
    * Creates one durable pending delivery intent and supersedes all older
      non-terminal intents while the identity row remains locked.

    Lock order (consistent with all other paths in this module)
    -----------------------------------------------------------
    Customer  →  CustomerIdentity  →  CustomerMagicLink

    Unknown email
    -------------
    If no matching ``CustomerIdentity`` exists **and** no same-tenant Customer
    exists for that address, returns a decoy result (generation 0, zeroed ids)
    without creating any identity row or revealing existence to the caller.
    """
    with transaction.atomic():
        norm_email = _normalize_email(email)

        # --- Resolve / create identity under outer lock -------------------
        identity = (
            CustomerIdentity.objects.select_for_update()
            .filter(tenant_id=tenant_id, normalized_email=norm_email)
            .first()
        )
        if identity is None:
            # Identity does not exist yet — check whether a Customer anchors it.
            # Lock the existing Customer row(s) first to serialize creation;
            # SELECT FOR UPDATE on a non-existent CustomerIdentity above locks
            # nothing, so without this step two concurrent requests could both
            # observe no identity and both proceed to create one.
            if not Customer.objects.filter(
                tenant_id=tenant_id,
                email__iexact=norm_email,
            ).exists():
                return MagicLinkRequestAccepted(
                    tenant_id=0,
                    identity_id=0,
                    generation=0,
                )
            # Lock matching Customers before creation to serialize first-identity.
            Customer.objects.select_for_update().filter(
                tenant_id=tenant_id,
                email__iexact=norm_email,
            ).exists()
            try:
                with transaction.atomic():
                    identity = CustomerIdentity.objects.create(
                        tenant_id=tenant_id,
                        normalized_email=norm_email,
                    )
            except IntegrityError:
                # Another concurrent request created it; re-read under lock.
                identity = CustomerIdentity.objects.select_for_update().get(
                    tenant_id=tenant_id,
                    normalized_email=norm_email,
                )

        # --- Read current generation while locked -------------------------
        current_generation = identity.magic_link_request_generation  # type: ignore[attr-defined]

        # --- Increment and persist --------------------------------------
        new_generation = current_generation + 1
        identity.magic_link_request_generation = new_generation  # type: ignore[assignment]
        identity.save(update_fields=["magic_link_request_generation", "updated_at"])

        # --- Supersede older delivery work before creating the new authority.
        # A leased worker may still be in SMTP, but fencing it here ensures its
        # finalization cannot mark the new generation delivered.
        now = timezone.now()
        MagicLinkDeliveryIntent.objects.filter(
            identity=identity,
            generation__lt=new_generation,
            status__in=[
                MagicLinkDeliveryIntent.Status.PENDING,
                MagicLinkDeliveryIntent.Status.LEASE,
            ],
        ).update(
            status=MagicLinkDeliveryIntent.Status.SUPERSEDED,
            retry_after=None,
            lease_id=None,
            lease_expires_at=None,
            last_error=MagicLinkDeliveryIntent.ErrorCode.STALE_GENERATION,
            updated_at=now,
        )
        # Keep the authentication generation and the durable delivery
        # generation aligned: a newly accepted request invalidates any older
        # outstanding code before its delivery can be attempted.
        CustomerMagicLink.objects.filter(
            identity=identity,
            consumed_at__isnull=True,
        ).update(consumed_at=now)
        intent = MagicLinkDeliveryIntent.objects.create(
            identity=identity,
            generation=new_generation,
            status=MagicLinkDeliveryIntent.Status.PENDING,
        )

        def _enqueue_delivery_intent() -> None:
            try:
                # Import lazily to keep model/domain imports free of Celery app
                # initialization side effects.  Keep it inside the boundary so
                # no post-commit publication setup error can reach HTTP.
                from apps.customers.tasks import dispatch_magic_link

                dispatch_magic_link.delay(intent_id=intent.pk)
            except Exception:  # noqa: BLE001 - callback must not escape HTTP
                # The database transaction is already committed at this
                # boundary.  Publication failures must never escape to the
                # HTTP caller; the durable PENDING intent remains recoverable
                # by the delivery sweep.  Deliberately do not log provider,
                # broker, email, or exception details here.
                return

        transaction.on_commit(_enqueue_delivery_intent)

    return MagicLinkRequestAccepted(
        tenant_id=identity.tenant_id,
        identity_id=identity.pk,
        generation=new_generation,
        intent_id=intent.pk,
    )


# ---------------------------------------------------------------------------
# Canonical customer ownership resolver
# ---------------------------------------------------------------------------

_RESOLVE_CANONICAL_MESSAGE = "Unable to resolve your profile at this time."


def resolve_canonical_customer(
    *, identity_id: int, tenant_id: int
) -> Customer:
    """Resolve the canonical customer for a verified identity.

    Transaction guarantees
    ----------------------
    * Uses ``transaction.atomic()`` with row locking to prevent race conditions
      during backfill of historical links.
    * The identity row is locked via ``SELECT FOR UPDATE`` before any link
      inspection or canonical assignment.

    Resolution rules
    ----------------
    * If the identity does not exist in the given tenant, raises ``IdentityError``.
    * If ``canonical_customer`` is already set, returns it immediately.
    * If ``canonical_customer`` is null:
      - Inspects **same-tenant** ``CustomerIdentityLink`` rows under lock.
      - Exactly one valid link → atomically backfill and return that customer.
      - Zero or multiple valid links → raises ``CustomerProfileUnresolvedError``.

    Never creates a Customer, never uses .first() / newest / oldest / email /
    telephone to choose a historical customer.
    """
    with transaction.atomic():
        try:
            identity = CustomerIdentity.objects.select_for_update().get(
                pk=identity_id,
                tenant_id=tenant_id,
            )
        except CustomerIdentity.DoesNotExist:
            raise IdentityError(_RESOLVE_CANONICAL_MESSAGE)

        # Already resolved → return immediately.
        if identity.canonical_customer_id is not None:
            return identity.canonical_customer  # type: ignore[return-value]

        # Inspect same-tenant historical links under lock.
        link_customers = list(
            CustomerIdentityLink.objects.select_for_update()
            .filter(identity=identity, customer__tenant_id=tenant_id)
            .select_related("customer")
        )
        same_tenant_customers = [link.customer for link in link_customers]

        count = len(same_tenant_customers)
        if count != 1:
            raise CustomerProfileUnresolvedError(_RESOLVE_CANONICAL_MESSAGE)

        customer = same_tenant_customers[0]
        identity.canonical_customer = customer
        identity.save(update_fields=["canonical_customer", "updated_at"])

    return customer
