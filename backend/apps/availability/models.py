"""Availability models aligned to the frozen BarberOS PDF ERD."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class StaffSchedule(models.Model):
    """Weekly recurring shift for a staff member at one location."""

    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="staff_schedules",
    )
    staff_member = models.ForeignKey(
        "staff.StaffMember",
        on_delete=models.CASCADE,
        related_name="schedules",
    )
    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.CASCADE,
        related_name="staff_schedules",
    )
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["weekday", "start_time"]

    def clean(self):
        super().clean()
        errors = {}
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            errors["end_time"] = "End time must be after start time."
        if self.staff_member_id and self.tenant_id and self.staff_member.tenant_id != self.tenant_id:
            errors["staff_member"] = "Staff member must belong to the same tenant."
        if self.location_id and self.tenant_id and self.location.tenant_id != self.tenant_id:
            errors["location"] = "Location must belong to the same tenant."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.staff_member.display_name} @ {self.location.name} — "
            f"{self.get_weekday_display()} {self.start_time}-{self.end_time}"
        )


class ScheduleBreak(models.Model):
    """Break period within a StaffSchedule."""

    schedule = models.ForeignKey(
        "availability.StaffSchedule",
        on_delete=models.CASCADE,
        related_name="breaks",
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    label = models.CharField(max_length=100, blank=True, default="")

    def clean(self):
        super().clean()
        errors = {}
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            errors["end_time"] = "End time must be after start time."
        if self.schedule_id:
            if self.start_time and self.start_time < self.schedule.start_time:
                errors["start_time"] = "Break must start within the schedule."
            if self.end_time and self.end_time > self.schedule.end_time:
                errors["end_time"] = "Break must end within the schedule."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        label = self.label or "Break"
        return f"{label} for {self.schedule.staff_member.display_name}: {self.start_time}-{self.end_time}"


class BlockedTime(models.Model):
    """Tenant/location period where bookings are blocked, optionally for one staff member."""

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="blocked_times",
    )
    staff_member = models.ForeignKey(
        "staff.StaffMember",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="blocked_time_slots",
    )
    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.CASCADE,
        related_name="blocked_times",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    reason = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_blocked_times",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_at"]
        constraints = [
            models.CheckConstraint(
                name="valid_blocked_time_range",
                condition=models.Q(end_at__gt=models.F("start_at")),
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            errors["end_at"] = "End time must be after start time."
        if self.staff_member_id and self.tenant_id and self.staff_member.tenant_id != self.tenant_id:
            errors["staff_member"] = "Staff member must belong to the same tenant."
        if self.location_id and self.tenant_id and self.location.tenant_id != self.tenant_id:
            errors["location"] = "Location must belong to the same tenant."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        who = self.staff_member.display_name if self.staff_member else "All staff"
        return f"{who}@{self.location.name} blocked {self.start_at:%Y-%m-%d}-{self.end_at:%Y-%m-%d}"


class LocationClosure(models.Model):
    """Tenant/location closure period from the PDF ERD."""

    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        related_name="location_closures",
    )
    location = models.ForeignKey(
        "tenants.Location",
        on_delete=models.CASCADE,
        related_name="closures",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-start_at"]
        constraints = [
            models.CheckConstraint(
                name="valid_location_closure_range",
                condition=models.Q(end_at__gt=models.F("start_at")),
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            errors["end_at"] = "End time must be after start time."
        if self.location_id and self.tenant_id and self.location.tenant_id != self.tenant_id:
            errors["location"] = "Location must belong to the same tenant."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.location.name} closed {self.start_at:%Y-%m-%d}-{self.end_at:%Y-%m-%d}"
