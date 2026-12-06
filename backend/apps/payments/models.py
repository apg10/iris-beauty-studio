"""Payment layer data models aligned to the frozen BarberOS PDF ERD."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Sum

from apps.bookings.models import BookingHold


class Payment(models.Model):
    """Tenant-scoped payment record shared by booking and commerce flows."""

    class ContextType(models.TextChoices):
        BOOKING = "BOOKING", "Booking"
        ORDER = "ORDER", "Order"

    class Purpose(models.TextChoices):
        DEPOSIT = "DEPOSIT", "Deposit"
        FULL_PAYMENT = "FULL_PAYMENT", "Full payment"
        REMAINING_BALANCE = "REMAINING_BALANCE", "Remaining balance"
        ORDER_PAYMENT = "ORDER_PAYMENT", "Order payment"
        LATE_CANCEL_FEE = "LATE_CANCEL_FEE", "Late cancel fee"
        NO_SHOW_FEE = "NO_SHOW_FEE", "No-show fee"

    class Provider(models.TextChoices):
        STRIPE = "STRIPE", "Stripe"
        MANUAL = "MANUAL", "Manual"
        CASH = "CASH", "Cash"
        CARD_IN_PERSON = "CARD_IN_PERSON", "Card in person"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"
        REFUNDED = "REFUNDED", "Refunded"
        PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED", "Partially refunded"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="payments",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payments",
    )
    context_type = models.CharField(max_length=20, choices=ContextType.choices)
    context_id = models.PositiveBigIntegerField()
    payment_purpose = models.CharField(max_length=30, choices=Purpose.choices)
    provider = models.CharField(max_length=30, choices=Provider.choices)
    idempotency_key = models.CharField(max_length=255, null=True, blank=True)
    provider_payment_id = models.CharField(max_length=255, null=True, blank=True)
    provider_checkout_session_id = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        unique=True,
    )
    provider_client_secret = models.CharField(max_length=500, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.PENDING,
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["tenant", "status", "created_at"]),
            models.Index(fields=["tenant", "context_type", "context_id"]),
            models.Index(fields=["provider", "provider_payment_id"]),
        ]
        constraints = [
            models.CheckConstraint(
                name="payment_non_negative_amount",
                condition=Q(amount__gte=0),
            ),
            models.CheckConstraint(
                name="payment_positive_context_id",
                condition=Q(context_id__gt=0),
            ),
            models.UniqueConstraint(
                name="unique_payment_provider_payment_id",
                fields=["provider", "provider_payment_id"],
                condition=Q(provider_payment_id__isnull=False)
                & ~Q(provider_payment_id=""),
            ),
            # Conditional unique: enforce idempotency only when key is present.
            models.UniqueConstraint(
                name="unique_customer_payment_idempotency_key",
                fields=["tenant", "customer", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False)
                & ~Q(idempotency_key=""),
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.amount is not None and self.amount < Decimal("0.00"):
            errors["amount"] = "Amount must be non-negative."

        if self.context_id is not None and self.context_id <= 0:
            errors["context_id"] = "Context id must be positive."

        if self.currency:
            self.currency = self.currency.upper()
        if len(self.currency or "") != 3 or not self.currency.isalpha():
            errors["currency"] = "Currency must be a three-letter ISO 4217 code."

        if self.customer_id and self.tenant_id and self.customer.tenant_id != self.tenant_id:
            errors["customer"] = "Customer must belong to the payment tenant."

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Payment({self.tenant_id}: {self.amount} {self.currency}, {self.status})"


class ReconciliationCase(models.Model):
    """Tracks late-payment scenarios where payment succeeded but booking hold expired."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        REFUND_INITIATED = "REFUND_INITIATED", "Refund initiated"
        REFUND_SUCCEEDED = "REFUND_SUCCEEDED", "Refund succeeded"
        REFUND_FAILED = "REFUND_FAILED", "Refund failed"
        MANUAL_REVIEW = "MANUAL_REVIEW", "Manual review"
        RESOLVED = "RESOLVED", "Resolved"

    class Decision(models.TextChoices):
        REFUND = "REFUND", "Refund"
        CREDIT = "CREDIT", "Store credit"
        MANUAL_REVIEW = "MANUAL_REVIEW", "Manual review"

    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="reconciliation_cases",
    )
    hold = models.ForeignKey(
        BookingHold,
        on_delete=models.PROTECT,
        related_name="reconciliation_cases",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    decision = models.CharField(
        max_length=20,
        choices=Decision.choices,
        null=True,
        blank=True,
    )
    reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["payment", "status"]),
        ]

    def __str__(self):
        return f"ReconciliationCase({self.payment_id}: {self.status})"


class RefundIntent(models.Model):
    """Tracks a refund initiation for late-payment reconciliation."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"

    reconciliation_case = models.ForeignKey(
        ReconciliationCase,
        on_delete=models.PROTECT,
        related_name="refund_intents",
    )
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="refund_intents",
    )
    provider_refund_id = models.CharField(max_length=255, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["reconciliation_case", "status"]),
        ]
        constraints = [
            models.CheckConstraint(
                name="refund_intent_non_negative_amount",
                condition=models.Q(amount__gte=0),
            ),
            models.UniqueConstraint(
                name="unique_refund_intent_provider_refund_id",
                fields=["provider_refund_id"],
                condition=models.Q(provider_refund_id__isnull=False)
                & ~models.Q(provider_refund_id=""),
            ),
        ]

    def __str__(self):
        return f"RefundIntent({self.reconciliation_case_id}: {self.status})"


class Refund(models.Model):
    """Refund record linked to a tenant-scoped Payment."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    provider_refund_id = models.CharField(max_length=255, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reason = models.TextField(blank=True, default="")
    created_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_refunds",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["tenant", "status", "created_at"]),
            models.Index(fields=["payment", "status"]),
        ]
        constraints = [
            models.CheckConstraint(
                name="refund_non_negative_amount",
                condition=Q(amount__gte=0),
            ),
            models.UniqueConstraint(
                name="unique_provider_refund_id",
                fields=["provider_refund_id"],
                condition=Q(provider_refund_id__isnull=False)
                & ~Q(provider_refund_id=""),
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.amount is not None and self.amount < Decimal("0.00"):
            errors["amount"] = "Amount must be non-negative."

        if self.currency:
            self.currency = self.currency.upper()
        if len(self.currency or "") != 3 or not self.currency.isalpha():
            errors["currency"] = "Currency must be a three-letter ISO 4217 code."

        if self.payment_id:
            if self.tenant_id and self.payment.tenant_id != self.tenant_id:
                errors["payment"] = "Payment must belong to the refund tenant."
            if self.currency and self.payment.currency != self.currency:
                errors["currency"] = "Refund currency must match the payment currency."
            if self.amount is not None:
                existing_total = (
                    Refund.objects.filter(payment=self.payment)
                    .exclude(pk=self.pk)
                    .exclude(status__in=[self.Status.FAILED, self.Status.CANCELLED])
                    .aggregate(total=Sum("amount"))["total"]
                    or Decimal("0.00")
                )
                if existing_total + self.amount > self.payment.amount:
                    errors["amount"] = "Total refunds cannot exceed payment amount."

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Refund({self.payment_id}: {self.amount} {self.currency}, {self.status})"


class WebhookEvent(models.Model):
    """Idempotency record for provider webhook processing."""

    class Status(models.TextChoices):
        RECEIVED = "RECEIVED", "Received"
        PROCESSED = "PROCESSED", "Processed"
        FAILED = "FAILED", "Failed"

    provider = models.CharField(max_length=30, choices=Payment.Provider.choices)
    provider_event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=150)
    payload = models.JSONField(default=dict, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.RECEIVED,
    )
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["provider", "status", "created_at"]),
            models.Index(fields=["event_type", "created_at"]),
        ]

    def __str__(self):
        return f"WebhookEvent({self.provider}: {self.provider_event_id}, {self.status})"
