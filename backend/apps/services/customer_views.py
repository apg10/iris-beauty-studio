"""Public, tenant-slug-scoped service catalog and availability views for Customer clients."""

import re
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.availability.models import BlockedTime, LocationClosure, StaffSchedule
from apps.bookings.models import Booking, BookingHold
from apps.bookings.slot_calculator import calculate_bookable_slots
from apps.services.models import Service, ServiceStaff
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant, TenantStatus

ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

BLOCKING_BOOKING_STATUSES = frozenset(
    [
        Booking.Status.AWAITING_PAYMENT,
        Booking.Status.CONFIRMED,
        Booking.Status.CHECKED_IN,
        Booking.Status.IN_SERVICE,
        Booking.Status.COMPLETED,
    ]
)


def _booking_occupied_window(booking):
    """Expand a booking's visible interval using its historical snapshots."""
    snapshots = list(booking.services.all())
    if not snapshots:
        return booking.start_at, booking.end_at

    first_snapshot = snapshots[0]
    last_snapshot = snapshots[-1]
    return (
        booking.start_at
        - timedelta(minutes=first_snapshot.buffer_before_minutes_snapshot),
        booking.end_at
        + timedelta(minutes=last_snapshot.buffer_after_minutes_snapshot),
    )


class PublicCustomerServiceSerializer(serializers.ModelSerializer):
    """Expose only customer-safe service catalog fields."""

    category_name = serializers.SerializerMethodField()

    class Meta:
        model = Service
        fields = [
            "id",
            "name",
            "description",
            "price",
            "duration_minutes",
            "currency",
            "category_name",
        ]
        read_only_fields = fields

    def get_category_name(self, obj):
        if obj.category is None or not obj.category.is_active:
            return None
        return obj.category.name


class PublicCustomerLocationSerializer(serializers.Serializer):
    """Expose customer-safe location fields."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    timezone = serializers.CharField()


class PublicCustomerStaffSerializer(serializers.Serializer):
    """Expose customer-safe staff member fields."""

    id = serializers.IntegerField()
    display_name = serializers.CharField()
    bio = serializers.CharField(default="")
    avatar_url = serializers.CharField(default="")


class PublicCustomerStaffListAPIView(APIView):
    """Return eligible staff for a given service and location (public)."""

    authentication_classes = []
    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request, tenant_slug):
        tenant = get_object_or_404(
            Tenant,
            slug__iexact=tenant_slug,
            status=TenantStatus.ACTIVE,
        )

        service_id_param = request.query_params.get("service_id")
        location_id_param = request.query_params.get("location_id")

        if not service_id_param:
            return Response(
                {"detail": "service_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not location_id_param:
            return Response(
                {"detail": "location_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            service_id_val = int(service_id_param)
        except (ValueError, TypeError):
            return Response(
                {"detail": "service_id must be a valid integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            location_id_val = int(location_id_param)
        except (ValueError, TypeError):
            return Response(
                {"detail": "location_id must be a valid integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        service = get_object_or_404(
            Service.objects.filter(tenant=tenant, is_active=True),
            pk=service_id_val,
        )
        location = get_object_or_404(
            Location.objects.filter(tenant=tenant, is_active=True),
            pk=location_id_val,
        )

        eligible_staff_ids = set(
            ServiceStaff.objects.filter(
                service=service,
                is_active=True,
                staff_member__is_active=True,
                staff_member__is_bookable=True,
                staff_member__tenant=tenant,
                staff_member__locations__location=location,
                staff_member__locations__location__tenant=tenant,
            ).values_list("staff_member_id", flat=True).distinct()
        )

        staff_members = list(
            StaffMember.objects.filter(pk__in=eligible_staff_ids)
            .order_by("display_name", "id")
            .values("id", "display_name", "bio", "avatar_url")
        )

        return Response(
            {
                "service": {
                    "id": service.pk,
                    "name": service.name,
                },
                "location": {
                    "id": location.pk,
                    "name": location.name,
                },
                "staff": PublicCustomerStaffSerializer(staff_members, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class PublicCustomerServiceCatalogView(APIView):
    """Return active services for an active tenant identified by public slug."""

    authentication_classes = []
    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request, tenant_slug):
        tenant = get_object_or_404(
            Tenant,
            slug__iexact=tenant_slug,
            status=TenantStatus.ACTIVE,
        )
        services = (
            Service.objects.filter(tenant=tenant, is_active=True)
            .select_related("category")
            .order_by("sort_order", "name")
        )
        locations = (
            Location.objects.filter(tenant=tenant, is_active=True)
            .values_list("id", "name", "timezone")
            .order_by("name", "id")
        )
        return Response(
            {
                "tenant": {
                    "slug": tenant.slug,
                    "name": tenant.name,
                    "timezone": tenant.timezone,
                    "currency": tenant.currency,
                },
                "locations": [
                    {"id": loc_id, "name": loc_name, "timezone": loc_tz}
                    for loc_id, loc_name, loc_tz in locations
                ],
                "services": PublicCustomerServiceSerializer(services, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class PublicCustomerAvailabilitySerializer(serializers.Serializer):
    """Expose customer-safe availability slot fields."""

    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    staff_member_id = serializers.IntegerField()


class PublicCustomerAvailabilityView(APIView):
    """Return backend-calculated available slots for a public tenant, service, location and date."""

    authentication_classes = []
    permission_classes = [AllowAny]
    http_method_names = ["get", "head", "options"]

    def get(self, request, tenant_slug):
        # 1. Resolve tenant by public slug — only ACTIVE tenants visible.
        tenant = get_object_or_404(
            Tenant,
            slug__iexact=tenant_slug,
            status=TenantStatus.ACTIVE,
        )

        # 2. Validate required query params.
        service_id_param = request.query_params.get("service_id")
        location_id_param = request.query_params.get("location_id")
        date_param = request.query_params.get("date")

        if not service_id_param:
            return Response(
                {"detail": "service_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not location_id_param:
            return Response(
                {"detail": "location_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not date_param:
            return Response(
                {"detail": "date is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 3. Parse and validate date.
        try:
            if not ISO_DATE_PATTERN.fullmatch(date_param):
                raise ValueError
            target_date = date.fromisoformat(date_param)
        except (ValueError, TypeError):
            return Response(
                {"detail": "Invalid date format. Use YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 4. Resolve service — must be active and belong to the tenant.
        try:
            service_id_val = int(service_id_param)
        except (ValueError, TypeError):
            return Response(
                {"detail": "service_id must be a valid integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        service = get_object_or_404(
            Service.objects.filter(tenant=tenant, is_active=True),
            pk=service_id_val,
        )

        # 5. Resolve location — must be active and belong to the tenant.
        try:
            location_id_val = int(location_id_param)
        except (ValueError, TypeError):
            return Response(
                {"detail": "location_id must be a valid integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        location = get_object_or_404(
            Location.objects.filter(tenant=tenant, is_active=True),
            pk=location_id_val,
        )

        # 5b. Optional staff_id parameter — validate + eligibility check.
        staff_id_param = request.query_params.get("staff_id")
        selected_staff_id = None
        if staff_id_param is not None:
            try:
                selected_staff_id = int(staff_id_param)
            except (ValueError, TypeError):
                return Response(
                    {"detail": "staff_id must be a valid integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # 6. Resolve eligible staff: active + bookable + active ServiceStaff for service
        #    + active StaffLocation for location.
        try:
            location_timezone = ZoneInfo(location.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            # Availability must fail closed; never silently reinterpret a
            # misconfigured location in UTC.
            return Response(
                {"detail": "Availability is unavailable for this location."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        weekday = target_date.weekday()

        eligible_staff_ids = set(
            ServiceStaff.objects.filter(
                service=service,
                is_active=True,
                staff_member__is_active=True,
                staff_member__is_bookable=True,
                staff_member__tenant=tenant,
                staff_member__locations__location=location,
                staff_member__locations__location__tenant=tenant,
            ).values_list("staff_member_id", flat=True).distinct()
        )

        if selected_staff_id is not None:
            # When staff_id is provided, verify it resolves to an eligible staff member.
            if selected_staff_id not in eligible_staff_ids:
                return Response(
                    {"detail": "The requested staff member is not eligible for this service and location."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            # Restrict to only the selected staff member.
            eligible_staff_ids = {selected_staff_id}

        if not eligible_staff_ids:
            return Response(
                {
                    "tenant": {"slug": tenant.slug, "name": tenant.name},
                    "location": {
                        "id": location.pk,
                        "name": location.name,
                        "timezone": location.timezone,
                    },
                    "service": {
                        "id": service.pk,
                        "name": service.name,
                        "duration_minutes": service.duration_minutes,
                        "price": str(service.price),
                        "currency": service.currency,
                    },
                    "date": target_date.isoformat(),
                    "slots": [],
                },
                status=status.HTTP_200_OK,
            )

        # 7. Build day boundaries in the location timezone.
        day_start_local = datetime.combine(
            target_date, dt_time.min, tzinfo=location_timezone
        )
        day_end_local = datetime.combine(
            target_date + timedelta(days=1),
            dt_time.min,
            tzinfo=location_timezone,
        )

        # 8. Query blocking bookings for eligible staff on the target date.
        blocking_bookings_qs = Booking.objects.filter(
            tenant=tenant,
            staff_member_id__in=eligible_staff_ids,
            location=location,
            status__in=BLOCKING_BOOKING_STATUSES,
            start_at__lt=day_end_local,
            end_at__gt=day_start_local,
        ).prefetch_related("services")

        # 9. Query blocking holds: ACTIVE non-expired + CONFIRMED linked to blocking bookings.
        now = timezone.now()
        blocking_holds_qs = BookingHold.objects.filter(
            tenant=tenant,
            staff_member_id__in=eligible_staff_ids,
            location=location,
            start_at__lt=day_end_local,
            end_at__gt=day_start_local,
        ).filter(
            Q(status=BookingHold.Status.ACTIVE, expires_at__gt=now)
            | Q(
                status=BookingHold.Status.CONFIRMED,
                booking__status__in=BLOCKING_BOOKING_STATUSES,
            )
        )

        booking_windows_by_staff = {}
        for booking in blocking_bookings_qs:
            booking_windows_by_staff.setdefault(booking.staff_member_id, []).append(
                _booking_occupied_window(booking)
            )

        hold_windows_by_staff = {}
        for hold in blocking_holds_qs:
            hold_windows_by_staff.setdefault(hold.staff_member_id, []).append(
                (hold.start_at, hold.end_at)
            )

        current_local = timezone.now().astimezone(location_timezone)

        # 10. Calculate slots per eligible staff using the shared slot calculator.
        all_slots = []
        seen_slots = set()

        for staff_id in sorted(eligible_staff_ids):
            schedules = list(
                StaffSchedule.objects.filter(
                    tenant=tenant,
                    location=location,
                    staff_member_id=staff_id,
                    weekday=weekday,
                    is_active=True,
                ).prefetch_related("breaks")
            )

            if not schedules:
                continue

            for schedule in schedules:
                slots = calculate_bookable_slots(
                    service_duration_minutes=service.duration_minutes,
                    date=target_date,
                    staff_schedule=schedule,
                    location_closures_qs=LocationClosure.objects.filter(
                        tenant=tenant,
                        location=location,
                    ),
                    blocked_times_qs=BlockedTime.objects.filter(
                        tenant=tenant,
                        location=location,
                    ),
                    buffer_before=service.buffer_before_minutes,
                    buffer_after=service.buffer_after_minutes,
                    location_timezone=location_timezone,
                )

                for slot in slots:
                    # A slot that has started is no longer bookable, including
                    # when the requested date is today.
                    if slot.start <= current_local:
                        continue

                    blocked = False
                    for occupied_start, occupied_end in booking_windows_by_staff.get(
                        staff_id, []
                    ):
                        if slot.start < occupied_end and slot.end > occupied_start:
                            blocked = True
                            break
                    if not blocked:
                        for occupied_start, occupied_end in hold_windows_by_staff.get(
                            staff_id, []
                        ):
                            if slot.start < occupied_end and slot.end > occupied_start:
                                blocked = True
                                break

                    if not blocked:
                        slot_key = (slot.start, slot.end, staff_id)
                        if slot_key in seen_slots:
                            continue
                        seen_slots.add(slot_key)
                        all_slots.append({
                            "start_at": slot.start,
                            "end_at": slot.end,
                            "staff_member_id": staff_id,
                        })

        # 11. Sort slots deterministically by start_at, then staff_member_id.
        all_slots.sort(key=lambda s: (s["start_at"], s["staff_member_id"]))

        # 12. Serialize and return.
        return Response(
            {
                "tenant": {"slug": tenant.slug, "name": tenant.name},
                "location": {
                    "id": location.pk,
                    "name": location.name,
                    "timezone": location.timezone,
                },
                "service": {
                    "id": service.pk,
                    "name": service.name,
                    "duration_minutes": service.duration_minutes,
                    "price": str(service.price),
                    "currency": service.currency,
                },
                "date": target_date.isoformat(),
                "slots": PublicCustomerAvailabilitySerializer(all_slots, many=True).data,
            },
            status=status.HTTP_200_OK,
        )
