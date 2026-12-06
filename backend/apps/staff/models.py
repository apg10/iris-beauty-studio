"""StaffMember and StaffLocation models for TASK-010.

Based on PDF ERD fields — no availability engine logic in this block.
Constraints and delete behavior follow existing tenant-owned model conventions.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models


class StaffMember(models.Model):
    """One operational profile for a person attached to a shop/tenant."""

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="staff_members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_profiles",
    )
    display_name = models.CharField(max_length=200)
    bio = models.TextField(blank=True, default="")
    avatar_url = models.URLField(blank=True, default="")
    role_label = models.CharField(max_length=100, blank=True, default="")
    is_bookable = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_name"]
        indexes = [
            models.Index(fields=["tenant", "is_active"]),
            models.Index(fields=["tenant", "is_bookable"]),
        ]
        constraints = [
            # One staff profile per tenant/user when user is known.
            models.UniqueConstraint(
                name="unique_tenant_user",
                fields=["tenant", "user"],
                condition=models.Q(user__isnull=False),
            )
        ]

    def __str__(self):
        name = self.display_name or "Untitled staff"
        return f"{name} ({self.tenant.name})"


class StaffLocation(models.Model):
    """Link a member of staff to one of the shop's locations."""

    staff_member = models.ForeignKey(
        "staff.StaffMember",
        on_delete=models.CASCADE,
        related_name="locations",
    )
    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.CASCADE,
        related_name="assigned_staff_memberships",
    )
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_primary", "staff_member__display_name"]
        constraints = [
            # One linked row per (staff, location) — prevents duplicate assignments.
            models.UniqueConstraint(
                name="unique_staff_location",
                fields=["staff_member", "location"],
            ),
            # Only one primary location per staff member.
            models.UniqueConstraint(
                name="one_primary_per_staff",
                fields=["staff_member"],
                condition=models.Q(is_primary=True),
            ),
        ]

    def __str__(self):
        return f"{self.staff_member} @ {self.location.name}"
