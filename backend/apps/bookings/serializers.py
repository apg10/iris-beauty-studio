"""Tenant-scoped serializers for the minimal booking operator API."""

from django.utils import timezone
from rest_framework import serializers

from apps.bookings.models import BookingHold
from apps.customers.models import Customer
from apps.services.models import Service, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location


class BookingHoldSerializer(serializers.ModelSerializer):
    """Read/write serializer for operator-created availability holds."""

    tenant_id = serializers.IntegerField(read_only=True)
    location_id = serializers.PrimaryKeyRelatedField(
        source="location",
        queryset=Location.objects.none(),
    )
    customer_id = serializers.PrimaryKeyRelatedField(
        source="customer",
        queryset=Customer.objects.none(),
        allow_null=True,
        required=False,
    )
    staff_member_id = serializers.PrimaryKeyRelatedField(
        source="staff_member",
        queryset=StaffMember.objects.none(),
    )
    service_id = serializers.PrimaryKeyRelatedField(
        source="service",
        queryset=Service.objects.none(),
    )
    end_at = serializers.DateTimeField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
    booking_id = serializers.IntegerField(read_only=True)
    payment_id = serializers.IntegerField(source="payment.pk", read_only=True, allow_null=True)

    class Meta:
        model = BookingHold
        fields = [
            "id",
            "tenant_id",
            "location_id",
            "customer_id",
            "staff_member_id",
            "service_id",
            "start_at",
            "end_at",
            "expires_at",
            "status",
            "booking_id",
            "payment_id",
            "created_at",
        ]
        read_only_fields = ["id", "tenant_id", "end_at", "expires_at", "status", "booking_id", "created_at"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tenant = self._tenant()
        if tenant is not None:
            self.fields["location_id"].queryset = tenant.locations.filter(is_active=True)
            self.fields["customer_id"].queryset = tenant.customers.all()
            self.fields["staff_member_id"].queryset = tenant.staff_members.filter(is_active=True)
            self.fields["service_id"].queryset = tenant.services.filter(is_active=True)

    def _tenant(self):
        return getattr(self.context.get("request"), "tenant", None)

    def validate(self, attrs):
        tenant = self._tenant()
        request = self.context.get("request")
        if tenant is None or request is None:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})

        start_at = attrs.get("start_at")
        if start_at is not None and timezone.is_naive(start_at):
            raise serializers.ValidationError({"detail": "All datetimes must include a timezone."})

        staff_member = attrs.get("staff_member")
        location = attrs.get("location")
        service = attrs.get("service")
        if not StaffLocation.objects.filter(
            staff_member=staff_member,
            location=location,
        ).exists():
            raise serializers.ValidationError(
                {"staff_member_id": "Staff member is not assigned to this location."}
            )
        if not ServiceStaff.objects.filter(
            service=service,
            staff_member=staff_member,
            is_active=True,
        ).exists():
            raise serializers.ValidationError({"staff_member_id": "Staff member is not eligible for this service."})
        if getattr(request, "role", None) == "BARBER" and staff_member.user_id != request.user.pk:
            raise serializers.ValidationError({"staff_member_id": "Barbers may only act for their own staff profile."})
        return attrs
