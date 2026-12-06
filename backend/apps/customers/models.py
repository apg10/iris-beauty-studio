"""Tenant-scoped customer profiles shared by Booking and Commerce."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def _normalize_email(value: str) -> str:
    return value.strip().casefold()


# ---------------------------------------------------------------------------
# CustomerIdentity
# ---------------------------------------------------------------------------

class CustomerIdentity(models.Model):
    """Verified email identity for a Customer, scoped to a single tenant.

    This model is **not** a Django ``User`` or ``TenantMembership``.  It is
    the canonical proof-of-ownership anchor used by magic-link consumption and
    session rotation flows.
    """

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="customer_identities",
    )
    normalized_email = models.EmailField(max_length=254)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    magic_link_request_generation = models.PositiveBigIntegerField(default=0)
    canonical_customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="canonical_identities",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                name="unique_identity_tenant_email",
                fields=["tenant", "normalized_email"],
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.canonical_customer_id
            and self.tenant_id
            and self.canonical_customer.tenant_id != self.tenant_id
        ):
            raise ValidationError(
                "canonical_customer must belong to the same tenant as CustomerIdentity."
            )

    def save(self, *args, **kwargs):
        self.normalized_email = _normalize_email(self.normalized_email)
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Identity({self.tenant_id} / {self.normalized_email})"


# ---------------------------------------------------------------------------
# CustomerIdentityLink
# ---------------------------------------------------------------------------

class CustomerIdentityLink(models.Model):
    """Explicit association between a verified identity and a historical guest Customer."""

    identity = models.ForeignKey(
        "CustomerIdentity",
        on_delete=models.CASCADE,
        related_name="links",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.CASCADE,
        related_name="identity_links",
    )
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                name="unique_identity_link_pair",
                fields=["identity", "customer"],
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.identity_id
            and self.customer_id
            and self.identity.tenant_id != self.customer.tenant_id
        ):
            raise ValidationError(
                "Customer identity and customer must belong to the same tenant."
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Link(identity={self.identity_id}, customer={self.customer_id})"


# ---------------------------------------------------------------------------
# CustomerMagicLink
# ---------------------------------------------------------------------------

class CustomerMagicLink(models.Model):
    """One-time opaque magic-link code stored as a SHA-256 hash.

    The raw code is **never** persisted or logged.
    """

    identity = models.ForeignKey(
        "CustomerIdentity",
        on_delete=models.CASCADE,
        related_name="magic_links",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        status = "consumed" if self.consumed_at else "active"
        return f"MagicLink({status})"


# ---------------------------------------------------------------------------
# MagicLinkDeliveryIntent
# ---------------------------------------------------------------------------


class MagicLinkDeliveryIntent(models.Model):
    """Durable, tenant-independent work record for magic-link delivery.

    This row deliberately contains no email address or token.  A worker owns
    an attempt only while it holds the random ``lease_id`` and a live lease.
    The database constraints make malformed state transitions impossible even
    when a worker crashes between SMTP operations.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        LEASE = "LEASE", "Lease"
        DELIVERED = "DELIVERED", "Delivered"
        SUPERSEDED = "SUPERSEDED", "Superseded"
        PERMANENT_FAILURE = "PERMANENT_FAILURE", "Permanent failure"

    class ErrorCode(models.TextChoices):
        DELIVERY_UNAVAILABLE = "delivery_unavailable", "Delivery unavailable"
        INVALID_DELIVERY_CONFIGURATION = (
            "invalid_delivery_configuration",
            "Invalid delivery configuration",
        )
        RETRY_EXHAUSTED = "retry_exhausted", "Retry exhausted"
        STALE_GENERATION = "stale_generation", "Stale generation"

    identity = models.ForeignKey(
        "CustomerIdentity",
        on_delete=models.CASCADE,
        related_name="delivery_intents",
    )
    generation = models.PositiveIntegerField()
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING,
    )
    attempt_count = models.PositiveIntegerField(default=0)
    retry_after = models.DateTimeField(null=True, blank=True)
    lease_id = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(
        max_length=128,
        choices=ErrorCode.choices,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                name="unique_delivery_intent_identity_generation",
                fields=["identity", "generation"],
            ),
            models.CheckConstraint(
                name="delivery_intent_status_timestamps",
                condition=(
                    (
                        models.Q(status="PENDING")
                        & models.Q(lease_id__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                        & models.Q(delivered_at__isnull=True)
                    )
                    | (
                        models.Q(status="LEASE")
                        & models.Q(lease_id__isnull=False)
                        & models.Q(lease_expires_at__isnull=False)
                        & models.Q(delivered_at__isnull=True)
                    )
                    | (
                        models.Q(status="DELIVERED")
                        & models.Q(lease_id__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                        & models.Q(retry_after__isnull=True)
                        & models.Q(delivered_at__isnull=False)
                    )
                    | (
                        models.Q(status__in=["SUPERSEDED", "PERMANENT_FAILURE"])
                        & models.Q(lease_id__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                        & models.Q(retry_after__isnull=True)
                        & models.Q(delivered_at__isnull=True)
                    )
                ),
            ),
            models.CheckConstraint(
                name="delivery_intent_last_error_code",
                condition=(
                    models.Q(last_error__isnull=True)
                    | models.Q(
                        last_error__in=[
                            "delivery_unavailable",
                            "invalid_delivery_configuration",
                            "retry_exhausted",
                            "stale_generation",
                        ]
                    )
                ),
            ),
        ]
        indexes = [
            models.Index(
                fields=["retry_after"],
                name="mli_pending_retry_idx",
                condition=models.Q(status="PENDING"),
            ),
            models.Index(
                fields=["lease_expires_at"],
                name="mli_lease_expiry_idx",
                condition=models.Q(status="LEASE"),
            ),
            models.Index(
                fields=["identity", "status"],
                name="mli_identity_status_idx",
            ),
        ]

    def __str__(self):
        return f"MagicLinkDeliveryIntent({self.identity_id}/{self.generation}/{self.status})"


# ---------------------------------------------------------------------------
# CustomerSession
# ---------------------------------------------------------------------------

class CustomerSession(models.Model):
    """Opaque Customer session token stored as a SHA-256 hash.

    The raw token is **never** persisted or logged.  When rotation occurs the
    prior active row is revoked (``revoked_at`` set) before a new row is
    inserted.
    """

    identity = models.ForeignKey(
        "CustomerIdentity",
        on_delete=models.CASCADE,
        related_name="sessions",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        status = "revoked" if self.revoked_at else "active"
        return f"Session({status})"


class Customer(models.Model):
    """A tenant-owned customer, optionally linked to a first-party user."""

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="customers",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="customer_profiles",
    )
    first_name = models.CharField(max_length=150, blank=True, default="")
    last_name = models.CharField(max_length=150, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    phone = models.CharField(max_length=50, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    total_bookings = models.PositiveIntegerField(default=0)
    no_show_count = models.PositiveIntegerField(default=0)
    cancelled_count = models.PositiveIntegerField(default=0)
    total_spent = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "email"]),
            models.Index(fields=["tenant", "phone"]),
            models.Index(fields=["tenant", "user"]),
        ]
        constraints = [
            models.UniqueConstraint(
                name="unique_customer_tenant_user",
                fields=["tenant", "user"],
                condition=models.Q(user__isnull=False),
            ),
            models.CheckConstraint(
                name="customer_non_negative_totals",
                condition=(
                    models.Q(total_bookings__gte=0)
                    & models.Q(no_show_count__gte=0)
                    & models.Q(cancelled_count__gte=0)
                    & models.Q(total_spent__gte=0)
                ),
            ),
        ]

    def __str__(self):
        name = " ".join(part for part in (self.first_name, self.last_name) if part).strip()
        return name or self.email or self.phone or f"Customer #{self.pk}"
