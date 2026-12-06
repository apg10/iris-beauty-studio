"""Customer-facing availability helpers — server-side selected-slot revalidation."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone as tz_utils

from apps.availability.models import BlockedTime, LocationClosure, StaffSchedule
from apps.bookings.slot_calculator import calculate_bookable_slots
from apps.services.models import Service, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


def is_customer_slot_bookable(
    *,
    tenant: Tenant,
    location: Location,
    service: Service,
    staff_member: StaffMember,
    start_at: datetime,
    now: datetime | None = None,
) -> bool:
    """Return True only when *start_at* exactly matches a generated customer slot.

    Fail closed (False) for any of these conditions:
      - cross-tenant inputs
      - inactive location / service
      - non-bookable staff member
      - staff not assigned to the location
      - staff not eligible for the service
      - naive start_at datetime
      - past or now start_at
      - invalid timezone on start_at
      - outside-schedule (no StaffSchedule for the day)
      - closure covering the slot
      - blocked time covering the slot

    This function does NOT create holds, bookings, payments, or modify
    customer identity in any way.
    """
    try:
        now = now or tz_utils.now()

        # ---- preconditions: all inputs must be valid -----------------------

        # Cross-tenant checks
        if getattr(tenant, "pk", None) is None:
            return False

        if getattr(location, "tenant_id", None) != tenant.pk:
            return False
        if getattr(service, "tenant_id", None) != tenant.pk:
            return False
        if getattr(staff_member, "tenant_id", None) != tenant.pk:
            return False

        # Active checks
        if not location.is_active:
            return False
        if not service.is_active:
            return False
        if not staff_member.is_active or not staff_member.is_bookable:
            return False

        # Staff assigned to location check
        if not _is_staff_assigned_to_location(staff_member, location):
            return False

        # Staff eligible for service check
        if not _is_staff_eligible_for_service(staff_member, service):
            return False

        # Timezone checks
        if tz_utils.is_naive(start_at):
            return False

        # Past/now check
        if start_at <= now:
            return False

        # ---- compute bookable slots in the location timezone --------------
        try:
            location_timezone = ZoneInfo(location.timezone)
        except (AttributeError, TypeError, ValueError, ZoneInfoNotFoundError):
            return False
        slot_date = start_at.astimezone(location_timezone).date()

        # Get active staff schedule for this weekday
        schedules = list(
            StaffSchedule.objects.filter(
                tenant=tenant,
                location=location,
                staff_member=staff_member,
                weekday=slot_date.weekday(),
                is_active=True,
            ).prefetch_related("breaks")
        )

        if not schedules:
            return False

        # Get closures and blocked times scoped to this tenant/location
        closures_qs = LocationClosure.objects.filter(
            tenant=tenant,
            location=location,
        )
        blocked_qs = BlockedTime.objects.filter(
            tenant=tenant,
            location=location,
        )

        # Calculate bookable slots for each schedule
        all_bookable_slots = []
        for schedule in schedules:
            slots = calculate_bookable_slots(
                service_duration_minutes=service.duration_minutes,
                date=slot_date,
                staff_schedule=schedule,
                location_closures_qs=closures_qs,
                blocked_times_qs=blocked_qs,
                buffer_before=service.buffer_before_minutes,
                buffer_after=service.buffer_after_minutes,
                location_timezone=location_timezone,
            )
            all_bookable_slots.extend(slots)

        # ---- check if start_at exactly matches any generated slot ---------
        for slot in all_bookable_slots:
            if slot.start == start_at:
                return True

        return False

    except Exception:  # noqa: BLE001 - defensive fail closed
        return False


def _is_staff_assigned_to_location(
    staff_member: StaffMember,
    location: Location,
) -> bool:
    """Check if staff member is assigned to the given location."""
    try:
        return StaffLocation.objects.filter(
            staff_member=staff_member,
            location=location,
        ).exists()
    except Exception:  # noqa: BLE001 - defensive fail closed
        return False


def _is_staff_eligible_for_service(
    staff_member: StaffMember,
    service: Service,
) -> bool:
    """Check if staff member is eligible to perform the given service."""
    try:
        return ServiceStaff.objects.filter(
            service=service,
            staff_member=staff_member,
            is_active=True,
        ).exists()
    except Exception:  # noqa: BLE001 - defensive fail closed
        return False
