"""Service catalog models for TASK-011: ServiceCategory, Service, ServiceStaff.

Per PDF ERD - no booking logic here. Prices are Decimal, never float.
All Service-scoped to tenant; cross-FK integrity enforced in clean().
Index and constraint lists are kept separate so Django schema editor
handles them correctly (Indexes must not be mixed into Meta.constraints).
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models


class ServiceCategory(models.Model):
    """Grouping of services within a single shop/tenant."""

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="service_categories",
    )
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                name="unique_category_tenant_name",
                fields=["tenant", "name"],
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.tenant.name})"


class Service(models.Model):
    """One bookable service offered by a tenant."""

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    category = models.ForeignKey(
        "services.ServiceCategory",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="services",
    )
    booking_policy = models.ForeignKey(
        "bookings.BookingPolicy",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="services",
    )
    price = models.DecimalField(max_digits=10, decimal_places=2)
    duration_minutes = models.PositiveIntegerField()
    currency = models.CharField(max_length=3, default="USD")
    buffer_before_minutes = models.PositiveSmallIntegerField(default=0)
    buffer_after_minutes = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="services",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                name="unique_service_tenant_name",
                fields=["tenant", "name"],
            )
        ]
        indexes = [
            # Separate list from constraints so Django schema editor
            # doesn't try to call .constraint_sql on Index objects.
            models.Index(fields=["tenant", "is_active"]),
        ]

    def clean(self):
        """Business-rule validations that DB-level can't express cleanly."""
        super().clean()
        if self.price is not None and self.price <= 0:
            raise ValidationError({"price": "Service price must be greater than zero."})
        if self.duration_minutes is not None and self.duration_minutes <= 0:
            raise ValidationError(
                {"duration_minutes": "Duration must be a positive integer."}
            )
        if self.buffer_before_minutes < 0:
            raise ValidationError({"buffer_before_minutes": "Buffer cannot be negative."})
        if self.buffer_after_minutes < 0:
            raise ValidationError({"buffer_after_minutes": "Buffer cannot be negative."})
        # Cross-tenant integrity: category must belong to the same tenant.
        if self.category_id and self.tenant_id:
            try:
                cat = ServiceCategory.objects.get(pk=self.category_id)
            except ServiceCategory.DoesNotExist:
                return  # FK will catch this later.
            if cat.tenant_id != self.tenant_id:
                raise ValidationError(
                    {"category": "Service category must belong to the same tenant."}
                )
        if self.booking_policy_id and self.tenant_id:
            try:
                policy = self.booking_policy
            except Exception:  # noqa: BLE001
                return
            if policy.tenant_id != self.tenant_id:
                raise ValidationError(
                    {"booking_policy": "Booking policy must belong to the same tenant."}
                )

    def __str__(self):
        return f"{self.name} @ {self.tenant.name}"


class ServiceStaff(models.Model):
    """Link a service to one or more staff members (who perform it)."""

    service = models.ForeignKey(
        "services.Service",
        on_delete=models.CASCADE,
        related_name="assigned_staff",
    )
    staff_member = models.ForeignKey(
        "staff.StaffMember",
        on_delete=models.CASCADE,
        related_name="assigned_services",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_active", "service__name"]
        constraints = [
            models.UniqueConstraint(
                name="unique_service_staff_link",
                fields=["service", "staff_member"],
            )
        ]
        indexes = [
            # Separate list from constraints so Django schema editor
            # doesn't try to call .constraint_sql on Index objects.
            models.Index(fields=["is_active"]),
        ]

    def clean(self):
        """Cross-tenant integrity across ServiceStaff links."""
        super().clean()
        if self.service_id and self.staff_member_id:
            try:
                svc = Service.objects.get(pk=self.service_id)
            except Service.DoesNotExist:
                return
            try:
                sm = StaffMember.objects.get(pk=self.staff_member_id)
            except StaffMember.DoesNotExist:
                return
            # service.tenant must match staff_member.tenant
            if svc.tenant_id != sm.tenant_id:
                raise ValidationError(
                    {
                        "staff_member": (
                            f"Staff member's tenant ({sm.tenant.name}) does not "
                            f"match service's tenant ({svc.tenant.name})."
                        )
                    }
                )

    def __str__(self):
        return f"{self.service} → {self.staff_member}"


# Re-imports for type hints in clean() methods above.
from apps.services.models import ServiceCategory  # noqa: F811
from apps.staff.models import StaffMember
