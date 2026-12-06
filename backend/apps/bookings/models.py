"""Booking policy model aligned to the frozen BarberOS PDF ERD."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class BookingPolicy(models.Model):
    """Configurable booking/payment rules scoped to a tenant."""

    class DepositType(models.TextChoices):
        NONE = "NONE", "None"
        FIXED = "FIXED", "Fixed"
        PERCENTAGE = "PERCENTAGE", "Percentage"
        FULL = "FULL", "Full"

    class Action(models.TextChoices):
        NO_FEE = "NO_FEE", "No fee"
        KEEP_DEPOSIT = "KEEP_DEPOSIT", "Keep deposit"
        CHARGE_FEE = "CHARGE_FEE", "Charge fee"

    class FeeType(models.TextChoices):
        FIXED = "FIXED", "Fixed"
        PERCENTAGE = "PERCENTAGE", "Percentage"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="booking_policies",
    )
    name = models.CharField(max_length=200)
    deposit_type = models.CharField(
        max_length=20,
        choices=DepositType.choices,
        default=DepositType.NONE,
    )
    deposit_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    cancellation_window_hours = models.PositiveIntegerField(default=24)
    late_cancel_action = models.CharField(
        max_length=20,
        choices=Action.choices,
        default=Action.NO_FEE,
    )
    late_cancel_fee_type = models.CharField(
        max_length=20,
        choices=FeeType.choices,
        null=True,
        blank=True,
    )
    late_cancel_fee_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    no_show_action = models.CharField(
        max_length=20,
        choices=Action.choices,
        default=Action.NO_FEE,
    )
    no_show_fee_type = models.CharField(
        max_length=20,
        choices=FeeType.choices,
        null=True,
        blank=True,
    )
    no_show_fee_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    allow_reschedule = models.BooleanField(default=True)
    reschedule_window_hours = models.PositiveIntegerField(default=24)
    payment_timeout_minutes = models.PositiveSmallIntegerField(default=1440)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "name"]
        constraints = [
            models.UniqueConstraint(
                name="unique_default_booking_policy_per_tenant",
                fields=["tenant"],
                condition=models.Q(is_default=True),
            ),
            models.UniqueConstraint(
                name="unique_bookingpolicy_tenant_name",
                fields=["tenant", "name"],
            ),
        ]

    def clean(self):
        super().clean()
        self._clean_deposit()
        self._clean_fee_pair(
            action=self.late_cancel_action,
            fee_type=self.late_cancel_fee_type,
            fee_value=self.late_cancel_fee_value,
            action_field="late_cancel_action",
            type_field="late_cancel_fee_type",
            value_field="late_cancel_fee_value",
        )
        self._clean_fee_pair(
            action=self.no_show_action,
            fee_type=self.no_show_fee_type,
            fee_value=self.no_show_fee_value,
            action_field="no_show_action",
            type_field="no_show_fee_type",
            value_field="no_show_fee_value",
        )

    def _clean_deposit(self):
        errors = {}
        value = self.deposit_value or Decimal("0.00")
        if value < 0:
            errors["deposit_value"] = "Deposit value must be non-negative."
        if self.deposit_type in {self.DepositType.NONE, self.DepositType.FULL}:
            if value != Decimal("0.00"):
                errors["deposit_value"] = (
                    "Deposit value must be 0 for NONE or FULL deposit types."
                )
        elif self.deposit_type == self.DepositType.PERCENTAGE:
            if value > Decimal("100.00"):
                errors["deposit_value"] = "Percentage deposit must be between 0 and 100."
        elif self.deposit_type == self.DepositType.FIXED and value <= 0:
            errors["deposit_value"] = "Fixed deposit must be greater than 0."

        if errors:
            raise ValidationError(errors)

    def _clean_fee_pair(
        self,
        *,
        action,
        fee_type,
        fee_value,
        action_field,
        type_field,
        value_field,
    ):
        errors = {}
        if action == self.Action.CHARGE_FEE:
            if fee_type is None:
                errors[type_field] = "Fee type is required when charging a fee."
            if fee_value is None:
                errors[value_field] = "Fee value is required when charging a fee."
            elif fee_value < 0:
                errors[value_field] = "Fee value must be non-negative."
            elif fee_type == self.FeeType.PERCENTAGE and fee_value > Decimal("100.00"):
                errors[value_field] = "Percentage fee must be between 0 and 100."
        else:
            if fee_type is not None:
                errors[type_field] = f"Fee type must be empty unless {action_field}=CHARGE_FEE."
            if fee_value is not None:
                errors[value_field] = f"Fee value must be empty unless {action_field}=CHARGE_FEE."

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        suffix = " (default)" if self.is_default else ""
        return f"BookingPolicy({self.tenant.name}: {self.name}{suffix})"


def _validate_same_tenant(errors, field_name, value, tenant_id):
    if value is not None and tenant_id and value.tenant_id != tenant_id:
        errors[field_name] = "Related object must belong to the same tenant."


class Booking(models.Model):
    """Appointment aggregate without lifecycle transition orchestration."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        AWAITING_PAYMENT = "AWAITING_PAYMENT", "Awaiting payment"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CHECKED_IN = "CHECKED_IN", "Checked in"
        IN_SERVICE = "IN_SERVICE", "In service"
        COMPLETED = "COMPLETED", "Completed"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"
        NO_SHOW = "NO_SHOW", "No show"

    class CreatedByType(models.TextChoices):
        CUSTOMER = "CUSTOMER", "Customer"
        ADMIN = "ADMIN", "Admin"
        BARBER = "BARBER", "Barber"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    staff_member = models.ForeignKey(
        "staff.StaffMember",
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    total_duration_minutes = models.PositiveIntegerField()
    subtotal_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    deposit_required_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    deposit_paid_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    remaining_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    currency = models.CharField(max_length=3, default="USD")
    booking_policy_snapshot = models.JSONField(default=dict)
    cancellation_reason = models.TextField(null=True, blank=True)
    no_show_reason = models.TextField(null=True, blank=True)
    created_by_type = models.CharField(
        max_length=10,
        choices=CreatedByType.choices,
    )
    created_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_bookings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_at", "id"]
        indexes = [
            models.Index(fields=["tenant", "start_at"]),
            models.Index(fields=["tenant", "status", "start_at"]),
            models.Index(fields=["staff_member", "start_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                name="booking_valid_time_range",
                condition=models.Q(end_at__gt=models.F("start_at")),
            ),
            models.CheckConstraint(
                name="booking_positive_duration",
                condition=models.Q(total_duration_minutes__gt=0),
            ),
            models.CheckConstraint(
                name="booking_non_negative_money",
                condition=(
                    models.Q(subtotal_amount__gte=0)
                    & models.Q(deposit_required_amount__gte=0)
                    & models.Q(deposit_paid_amount__gte=0)
                    & models.Q(remaining_amount__gte=0)
                ),
            ),
            models.CheckConstraint(
                name="booking_deposit_amount_order",
                condition=(
                    models.Q(deposit_paid_amount__lte=models.F("deposit_required_amount"))
                    & models.Q(deposit_required_amount__lte=models.F("subtotal_amount"))
                ),
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.start_at and self.end_at:
            if timezone.is_naive(self.start_at):
                errors["start_at"] = "Datetime must include a timezone."
            if timezone.is_naive(self.end_at):
                errors["end_at"] = "Datetime must include a timezone."
            if self.end_at <= self.start_at:
                errors["end_at"] = "End time must be after start_at."
        _validate_same_tenant(errors, "location", self.location if self.location_id else None, self.tenant_id)
        _validate_same_tenant(errors, "customer", self.customer if self.customer_id else None, self.tenant_id)
        _validate_same_tenant(
            errors,
            "staff_member",
            self.staff_member if self.staff_member_id else None,
            self.tenant_id,
        )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Booking({self.tenant_id}: {self.start_at:%Y-%m-%d %H:%M})"


class BookingService(models.Model):
    """Historical service snapshot attached to a Booking."""

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="services",
    )
    service = models.ForeignKey(
        "services.Service",
        on_delete=models.PROTECT,
        related_name="booking_services",
    )
    service_name_snapshot = models.CharField(max_length=200)
    price_snapshot = models.DecimalField(max_digits=12, decimal_places=2)
    duration_minutes_snapshot = models.PositiveIntegerField()
    buffer_before_minutes_snapshot = models.PositiveSmallIntegerField(default=0)
    buffer_after_minutes_snapshot = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                name="bookingservice_positive_duration",
                condition=models.Q(duration_minutes_snapshot__gt=0),
            ),
            models.CheckConstraint(
                name="bookingservice_non_negative_values",
                condition=(
                    models.Q(price_snapshot__gte=0)
                    & models.Q(buffer_before_minutes_snapshot__gte=0)
                    & models.Q(buffer_after_minutes_snapshot__gte=0)
                ),
            ),
        ]

    def clean(self):
        super().clean()
        if self.booking_id and self.service_id and self.booking.tenant_id != self.service.tenant_id:
            raise ValidationError({"service": "Service must belong to the booking tenant."})


class BookingStatusHistory(models.Model):
    """Append-only status transition record for a Booking."""

    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name="status_history",
    )
    from_status = models.CharField(
        max_length=20,
        choices=Booking.Status.choices,
        null=True,
        blank=True,
    )
    to_status = models.CharField(max_length=20, choices=Booking.Status.choices)
    changed_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="booking_status_changes",
    )
    reason = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class BookingHold(models.Model):
    """Temporary availability hold; payment linkage is deferred to Payments."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CONFIRMED = "CONFIRMED", "Confirmed"
        EXPIRED = "EXPIRED", "Expired"
        RELEASED = "RELEASED", "Released"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="booking_holds",
    )
    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.PROTECT,
        related_name="booking_holds",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="booking_holds",
    )
    staff_member = models.ForeignKey(
        "staff.StaffMember",
        on_delete=models.PROTECT,
        related_name="booking_holds",
    )
    service = models.ForeignKey(
        "services.Service",
        on_delete=models.PROTECT,
        related_name="booking_holds",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    booking = models.ForeignKey(
        Booking,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="holds",
    )
    payment = models.ForeignKey(
        "payments.Payment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="booking_holds",
    )
    # Customer-facing retry identity.  NULL keeps the established operator
    # endpoint backwards compatible; customer-created holds always populate it.
    idempotency_key = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        unique=True,
    )
    # Only the SHA-256 digest is persisted.  The raw capability is returned
    # once by the anonymous hold endpoint and is never logged or serialized from
    # the model.
    guest_token_hash = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
    )
    service_name_snapshot = models.CharField(max_length=200, null=True, blank=True)
    service_price_snapshot = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    duration_minutes_snapshot = models.PositiveIntegerField(null=True, blank=True)
    buffer_before_minutes_snapshot = models.PositiveSmallIntegerField(null=True, blank=True)
    buffer_after_minutes_snapshot = models.PositiveSmallIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, null=True, blank=True)
    subtotal_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    due_now_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    remaining_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    booking_policy_snapshot = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["expires_at", "id"]
        indexes = [
            models.Index(fields=["tenant", "status", "expires_at"]),
            models.Index(fields=["staff_member", "start_at", "end_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                name="bookinghold_valid_time_range",
                condition=models.Q(end_at__gt=models.F("start_at")),
            ),
            # Legacy quote (all NULL) OR complete frozen quote (all NOT NULL).
            models.CheckConstraint(
                name="bookinghold_complete_quote_or_legacy",
                condition=(
                    models.Q(
                        service_name_snapshot__isnull=True,
                        service_price_snapshot__isnull=True,
                        duration_minutes_snapshot__isnull=True,
                        buffer_before_minutes_snapshot__isnull=True,
                        buffer_after_minutes_snapshot__isnull=True,
                        currency__isnull=True,
                        subtotal_amount__isnull=True,
                        due_now_amount__isnull=True,
                        remaining_amount__isnull=True,
                        booking_policy_snapshot__isnull=True,
                    )
                    | models.Q(
                        service_name_snapshot__isnull=False,
                        service_price_snapshot__isnull=False,
                        duration_minutes_snapshot__isnull=False,
                        buffer_before_minutes_snapshot__isnull=False,
                        buffer_after_minutes_snapshot__isnull=False,
                        currency__isnull=False,
                        subtotal_amount__isnull=False,
                        due_now_amount__isnull=False,
                        remaining_amount__isnull=False,
                        booking_policy_snapshot__isnull=False,
                    )
                ),
            ),
            # Complete quote: financial amounts must be non-negative (NULL-permissive).
            models.CheckConstraint(
                name="bookinghold_non_negative_money",
                condition=(
                    models.Q(subtotal_amount__gte=0)
                    | models.Q(subtotal_amount__isnull=True)
                )
                & (
                    models.Q(due_now_amount__gte=0)
                    | models.Q(due_now_amount__isnull=True)
                )
                & (
                    models.Q(remaining_amount__gte=0)
                    | models.Q(remaining_amount__isnull=True)
                ),
            ),
            # Complete quote: deposit order (due_now <= subtotal), NULL-permissive.
            models.CheckConstraint(
                name="bookinghold_deposit_order",
                condition=(
                    models.Q(due_now_amount__isnull=True)
                    | models.Q(subtotal_amount__isnull=True)
                    | models.Q(due_now_amount__lte=models.F("subtotal_amount"))
                ),
            ),
            # Complete quote: balance invariant (due_now + remaining == subtotal), NULL-permissive.
            models.CheckConstraint(
                name="bookinghold_quote_amounts_balance",
                condition=(
                    models.Q(due_now_amount__isnull=True)
                    | models.Q(subtotal_amount__isnull=True)
                    | models.Q(remaining_amount__isnull=True)
                    | models.Q(due_now_amount=models.F("subtotal_amount") - models.F("remaining_amount"))
                ),
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        for field_name in ("location", "customer", "staff_member", "service"):
            value = getattr(self, field_name, None) if getattr(self, f"{field_name}_id", None) else None
            _validate_same_tenant(errors, field_name, value, self.tenant_id)
        if self.booking_id:
            _validate_same_tenant(errors, "booking", self.booking, self.tenant_id)
        if self.payment_id and self.tenant_id and self.payment.tenant_id != self.tenant_id:
            errors["payment"] = "Payment must belong to the booking hold tenant."
        if self.start_at and self.end_at:
            if timezone.is_naive(self.start_at):
                errors["start_at"] = "Datetime must include a timezone."
            if timezone.is_naive(self.end_at):
                errors["end_at"] = "Datetime must include a timezone."
            if self.end_at <= self.start_at:
                errors["end_at"] = "End time must be after start_at."
        if self.expires_at and timezone.is_naive(self.expires_at):
            errors["expires_at"] = "Datetime must include a timezone."
        # Sum invariant: when quote is complete, due_now + remaining == subtotal.
        if all(getattr(self, f, None) is not None for f in (
            "service_name_snapshot", "service_price_snapshot",
            "duration_minutes_snapshot", "currency",
            "subtotal_amount", "due_now_amount", "remaining_amount",
            "booking_policy_snapshot",
        )):
            # Non-negative financial amounts.
            if self.due_now_amount < 0 or self.remaining_amount < 0 or self.subtotal_amount < 0:
                errors["non_negative"] = (
                    "When quote is complete, all financial amounts must be non-negative."
                )
            # Deposit order: due_now <= subtotal.
            elif self.due_now_amount > self.subtotal_amount:
                errors["deposit_order"] = (
                    "When quote is complete, due_now_amount must not exceed subtotal_amount."
                )
            # Sum invariant: due_now + remaining == subtotal.
            elif self.due_now_amount + self.remaining_amount != self.subtotal_amount:
                errors["sum_invariant"] = (
                    "When quote is complete, due_now_amount + remaining_amount must equal subtotal_amount."
                )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"BookingHold({self.tenant_id}: {self.start_at:%Y-%m-%d %H:%M}, {self.status})"
