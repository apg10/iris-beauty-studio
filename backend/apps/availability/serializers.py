"""Serializers for the tenant-scoped Staff Scheduling API (TASK-015)."""

from django.utils import timezone
from rest_framework import serializers

from apps.availability.models import BlockedTime, ScheduleBreak, StaffSchedule
from apps.staff.models import StaffMember
from apps.tenants.models import Location


class BreakNestedSerializer(serializers.ModelSerializer):
    """Read-only nested breaks for staff schedules."""

    class Meta:
        model = ScheduleBreak
        fields = ["id", "start_time", "end_time", "label"]
        read_only_fields = ("id",)


class ScheduleBreakSerializer(serializers.ModelSerializer):
    """Write serializer for schedule breaks. Only used via nested POST/PUT/DELETE routes."""

    class Meta:
        model = ScheduleBreak
        fields = ["id", "schedule_id", "start_time", "end_time", "label"]
        read_only_fields = ("id", "schedule_id")

    def _parent_schedule(self):
        schedule = self.context.get("schedule")
        if schedule is not None:
            return schedule

        if self.instance is not None:
            return self.instance.schedule

        schedule_pk = self.context.get("schedule_pk")
        tenant = self.context.get("tenant")
        if schedule_pk and tenant:
            return StaffSchedule.objects.filter(
                pk=schedule_pk,
                tenant=tenant,
            ).first()
        return None

    def validate(self, attrs):
        schedule = self._parent_schedule()
        if schedule is None:
            raise serializers.ValidationError({"schedule": "Schedule context is required."})

        start_time = attrs.get(
            "start_time",
            self.instance.start_time if self.instance is not None else None,
        )
        end_time = attrs.get(
            "end_time",
            self.instance.end_time if self.instance is not None else None,
        )
        errors = {}
        if start_time and end_time and end_time <= start_time:
            errors["end_time"] = "End time must be after start time."
        if start_time and start_time < schedule.start_time:
            errors["start_time"] = "Break must start within the schedule."
        if end_time and end_time > schedule.end_time:
            errors["end_time"] = "Break must end within the schedule."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def create(self, validated_data):
        validated_data["schedule"] = self._parent_schedule()
        return super().create(validated_data)


class StaffScheduleSerializer(serializers.ModelSerializer):
    """Read/write serializer for staff weekly schedules with nested breaks."""

    tenant_id = serializers.IntegerField(read_only=True)
    staff_member_id = serializers.PrimaryKeyRelatedField(
        source="staff_member",
        queryset=StaffMember.objects.none(),
    )
    location_id = serializers.PrimaryKeyRelatedField(
        source="location",
        queryset=Location.objects.none(),
    )
    weekday_display = serializers.CharField(source="get_weekday_display", read_only=True)
    breaks = BreakNestedSerializer(many=True, read_only=True)

    class Meta:
        model = StaffSchedule
        fields = [
            "id",
            "tenant_id",
            "staff_member_id",
            "location_id",
            "weekday",
            "weekday_display",
            "breaks",
            "start_time",
            "end_time",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ("id", "tenant_id", "created_at", "updated_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tenant = self._tenant()
        if tenant:
            self.fields["staff_member_id"].queryset = tenant.staff_members.all()
            self.fields["location_id"].queryset = tenant.locations.all()

    def _tenant(self):
        request = self.context.get("request")
        return getattr(request, "tenant", None)

    def validate_weekday(self, value):
        """Accept weekday as 1-based from the API (Mon-Sun), store as 0-based."""
        if not isinstance(value, int) or not (1 <= value <= 7):
            raise serializers.ValidationError(
                "Weekday must be an integer between 1 (Monday) and 7 (Sunday).")
        return value - 1

    def validate(self, attrs):
        tenant = self._tenant()
        if not tenant:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})

        # pdf-correction #4 — ensure FKs resolve within this tenant.
        staff_member = attrs.get("staff_member")
        location = attrs.get("location")
        if staff_member and staff_member.tenant_id != tenant.pk:
            raise serializers.ValidationError(
                {"staff_member": "Staff member must belong to this tenant."})
        if location and location.tenant_id != tenant.pk:
            raise serializers.ValidationError(
                {"location": "Location must belong to this tenant."})

        start_time, end_time = attrs.get("start_time"), attrs.get("end_time")
        if start_time and end_time and end_time <= start_time:
            raise serializers.ValidationError(
                {"end_time": "End time must be after start time."})
        return attrs

    def create(self, validated_data):
        tenant = getattr(self.context["request"], "tenant", None)
        if not tenant:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})
        validated_data["tenant"] = tenant
        return super().create(validated_data)


class BlockedTimeSerializer(serializers.ModelSerializer):
    """Read/write serializer for tenant-scoped blocked periods."""

    tenant_id = serializers.IntegerField(read_only=True)
    staff_member_id = serializers.PrimaryKeyRelatedField(
        source="staff_member",
        queryset=StaffMember.objects.none(),
        allow_null=True,
        required=False,
    )
    location_id = serializers.PrimaryKeyRelatedField(
        source="location",
        queryset=Location.objects.none(),
    )
    created_by_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = BlockedTime
        fields = [
            "id",
            "tenant_id",
            "staff_member_id",
            "location_id",
            "start_at",
            "end_at",
            "reason",
            "created_by_id",
            "created_at",
        ]
        read_only_fields = ("id", "tenant_id", "created_by_id", "created_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tenant = self._tenant()
        if tenant:
            self.fields["staff_member_id"].queryset = tenant.staff_members.all()
            self.fields["location_id"].queryset = tenant.locations.all()

    def _tenant(self):
        request = self.context.get("request")
        return getattr(request, "tenant", None)

    def validate(self, attrs):
        tenant = self._tenant()
        if tenant is None:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})

        staff_member = attrs.get("staff_member")
        location = attrs.get("location")
        if staff_member and staff_member.tenant_id != tenant.pk:
            raise serializers.ValidationError(
                {"staff_member_id": "Staff member must belong to this tenant."}
            )
        if location and location.tenant_id != tenant.pk:
            raise serializers.ValidationError(
                {"location_id": "Location must belong to this tenant."}
            )

        start_at = attrs.get(
            "start_at",
            self.instance.start_at if self.instance is not None else None,
        )
        end_at = attrs.get(
            "end_at",
            self.instance.end_at if self.instance is not None else None,
        )
        errors = {}
        if start_at and timezone.is_naive(start_at):
            errors["start_at"] = "Datetime must include a timezone."
        if end_at and timezone.is_naive(end_at):
            errors["end_at"] = "Datetime must include a timezone."
        if start_at and end_at and end_at <= start_at:
            errors["end_at"] = "End time must be after start time."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def create(self, validated_data):
        tenant = self._tenant()
        if tenant is None:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})
        validated_data["tenant"] = tenant
        validated_data["created_by"] = self.context["request"].user
        return super().create(validated_data)
