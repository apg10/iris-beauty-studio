"""Tenant-scoped DRF viewsets for availability APIs."""

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.response import Response

from apps.accounts.permissions import has_active_membership, has_any_role
from apps.availability.models import BlockedTime, ScheduleBreak, StaffSchedule
from apps.availability.serializers import (
    BlockedTimeSerializer,
    ScheduleBreakSerializer,
    StaffScheduleSerializer,
)
from apps.staff.models import StaffMember


def _lock_staff_member(staff_member):
    """Coordinate availability writes with booking-hold creation locks."""
    if staff_member is None:
        return
    StaffMember.objects.select_for_update().filter(
        pk=staff_member.pk,
        tenant_id=staff_member.tenant_id,
    ).exists()


def _lock_location_staff(tenant, location):
    if tenant is None or location is None:
        return
    list(
        StaffMember.objects.select_for_update()
        .filter(
            tenant=tenant,
            is_active=True,
            is_bookable=True,
            locations__location=location,
        )
        .distinct()
        .values_list("pk", flat=True)
    )


def _lock_availability_scope(*, tenant, location, staff_member=None):
    if staff_member is not None:
        _lock_staff_member(staff_member)
    else:
        _lock_location_staff(tenant, location)


class IsSchedulingMember(BasePermission):
    """Require tenant context, active membership, and admin role for writes.

    pdf-correction #2: has_object_permission checks obj.schedule.tenant_id
    because ScheduleBreak has no direct tenant field.
    """

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False

        tenant = getattr(request, "tenant", None)
        membership = getattr(request, "membership", None)
        if tenant is None or not has_active_membership(membership):
            return False

        if request.method in SAFE_METHODS:
            return True
        return has_any_role(membership, ("OWNER", "MANAGER"))

    def has_object_permission(self, request, view, obj):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return False
        # PDF-correction #2: breaks have no direct tenant; check via schedule.
        if isinstance(obj, ScheduleBreak):
            schedule_tenant = getattr(getattr(obj, "schedule", None), "tenant_id", None)
            return schedule_tenant == tenant.pk
        return getattr(obj, "tenant_id", None) == tenant.pk


class StaffScheduleViewSet(viewsets.ModelViewSet):
    """CRUD for staff weekly schedules, scoped to the authenticated tenant."""

    serializer_class = StaffScheduleSerializer
    permission_classes = [IsSchedulingMember]

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return StaffSchedule.objects.none()

        qs = (
            StaffSchedule.objects.filter(tenant=tenant)
            .select_related("staff_member", "location")
            .prefetch_related("breaks")
            .order_by("weekday", "start_time")
        )

        # pdf-correction #5: day_of_week 1-7 maps to weekday 0-6.
        day_of_week = self.request.query_params.get("day_of_week")
        if day_of_week is not None:
            try:
                idx = int(day_of_week)
                if not (1 <= idx <= 7):
                    raise ValidationError(
                        {"day_of_week": "Must be between 1 (Monday) and 7 (Sunday)."}
                    )
                qs = qs.filter(**self.weekday_filter(idx))
            except ValueError:
                raise ValidationError({"day_of_week": "Must be an integer."})

        # pdf-correction #5: date=YYYY-MM-DD uses Python weekday().
        date_param = self.request.query_params.get("date")
        if date_param is not None:
            from datetime import date
            try:
                dt = date.fromisoformat(date_param)
                qs = qs.filter(weekday=dt.weekday())
            except ValueError:
                raise ValidationError({"date": "Must be in YYYY-MM-DD format."})

        staff_id = self.request.query_params.get("staff_id")
        if staff_id is not None:
            qs = qs.filter(staff_member_id=staff_id)

        location_id = self.request.query_params.get("location_id")
        if location_id is not None:
            qs = qs.filter(location_id=location_id)

        return qs

    @staticmethod
    def weekday_filter(value):
        """Return a Q-like filter for the given 1-based day_of_week."""
        idx_map = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6}
        return {"weekday": idx_map.get(value)}

    def destroy(self, request, *args, **kwargs):
        """pdf-correction #6: soft-delete sets is_active=False."""
        instance = self.get_object()
        with transaction.atomic():
            _lock_staff_member(instance.staff_member)
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_create(self, serializer):
        with transaction.atomic():
            _lock_staff_member(serializer.validated_data.get("staff_member"))
            serializer.save()

    def perform_update(self, serializer):
        with transaction.atomic():
            old_staff = serializer.instance.staff_member
            new_staff = serializer.validated_data.get("staff_member", old_staff)
            _lock_staff_member(old_staff)
            if new_staff.pk != old_staff.pk:
                _lock_staff_member(new_staff)
            serializer.save()


class ScheduleBreakViewSet(viewsets.ModelViewSet):
    """CRUD for schedule breaks, scoped under parent staff_schedule."""

    permission_classes = [IsSchedulingMember]
    serializer_class = ScheduleBreakSerializer

    def _get_parent_schedule(self):
        """Retrieve or return 404 the parent schedule within tenant scope.

        pdf-correction #2: break querysets must be filtered by
        schedule__tenant=request.tenant to avoid exposing cross-tenant breaks.
        """
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return None

        schedule_pk = self.kwargs.get("schedule_pk")
        schedule = StaffSchedule.objects.filter(
            pk=schedule_pk, tenant=tenant
        ).select_related("location").first()
        if schedule is None:
            raise Http404("Staff schedule not found.")
        return schedule

    def get_queryset(self):
        schedule = self._get_parent_schedule()
        if schedule is None:
            return ScheduleBreak.objects.none()
        return schedule.breaks.all().order_by("start_time")

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        schedule = getattr(self, "_parent_schedule", None) or self._get_parent_schedule()
        if schedule:
            ctx["schedule_pk"] = schedule.pk
            ctx["tenant"] = schedule.tenant
        return ctx

    def perform_create(self, serializer):
        schedule = self._get_parent_schedule()
        with transaction.atomic():
            _lock_staff_member(schedule.staff_member)
            serializer.save(schedule=schedule)

    def perform_update(self, serializer):
        schedule = self._get_parent_schedule()
        with transaction.atomic():
            _lock_staff_member(schedule.staff_member)
            serializer.save()

    def destroy(self, request, *args, **kwargs):
        """pdf-correction #6: hard-delete is acceptable for breaks."""
        instance = self.get_object()
        with transaction.atomic():
            _lock_staff_member(instance.schedule.staff_member)
            instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class BlockedTimeViewSet(viewsets.ModelViewSet):
    """CRUD for tenant/location blocked periods."""

    permission_classes = [IsSchedulingMember]
    serializer_class = BlockedTimeSerializer

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return BlockedTime.objects.none()

        queryset = BlockedTime.objects.filter(tenant=tenant).select_related(
            "staff_member",
            "location",
            "created_by",
        )

        location_id = self.request.query_params.get("location_id")
        if location_id is not None:
            queryset = queryset.filter(location_id=self._parse_id("location_id", location_id))

        staff_member_id = self.request.query_params.get("staff_member_id")
        if staff_member_id is not None:
            queryset = queryset.filter(
                staff_member_id=self._parse_id("staff_member_id", staff_member_id)
            )

        range_start = self._parse_datetime("start_at")
        range_end = self._parse_datetime("end_at")
        if (range_start is None) != (range_end is None):
            raise ValidationError(
                {"detail": "start_at and end_at must be provided together."}
            )
        if range_start and range_end:
            if range_end <= range_start:
                raise ValidationError({"end_at": "Must be after start_at."})
            queryset = queryset.filter(
                start_at__lt=range_end,
                end_at__gt=range_start,
            )

        return queryset

    def _parse_id(self, field_name, value):
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            raise ValidationError({field_name: "Must be an integer."})
        if parsed <= 0:
            raise ValidationError({field_name: "Must be a positive integer."})
        return parsed

    def _parse_datetime(self, field_name):
        value = self.request.query_params.get(field_name)
        if value is None:
            return None
        parsed = parse_datetime(value)
        if parsed is None or timezone.is_naive(parsed):
            raise ValidationError(
                {field_name: "Must be a timezone-aware ISO datetime."}
            )
        return parsed

    def _lock_instance_scope(self, instance):
        if instance is None:
            return
        _lock_availability_scope(
            tenant=instance.tenant,
            location=instance.location,
            staff_member=instance.staff_member,
        )

    def _lock_validated_scope(self, serializer):
        instance = serializer.instance
        tenant = getattr(self.request, "tenant", None)
        location = serializer.validated_data.get(
            "location",
            instance.location if instance is not None else None,
        )
        staff_member = serializer.validated_data.get(
            "staff_member",
            instance.staff_member if instance is not None else None,
        )
        _lock_availability_scope(
            tenant=tenant,
            location=location,
            staff_member=staff_member,
        )

    def perform_create(self, serializer):
        with transaction.atomic():
            self._lock_validated_scope(serializer)
            serializer.save()

    def perform_update(self, serializer):
        with transaction.atomic():
            self._lock_instance_scope(serializer.instance)
            self._lock_validated_scope(serializer)
            serializer.save()

    def perform_destroy(self, instance):
        with transaction.atomic():
            self._lock_instance_scope(instance)
            instance.delete()
