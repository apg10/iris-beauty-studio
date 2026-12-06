"""Serializers for the tenant-scoped service catalog API."""

from decimal import Decimal

from rest_framework import serializers

from apps.bookings.models import BookingPolicy
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffMember


class ServiceCategorySerializer(serializers.ModelSerializer):
    """Read/write serializer for service categories."""

    services_count = serializers.IntegerField(source="services.count", read_only=True)

    class Meta:
        model = ServiceCategory
        fields = [
            "id",
            "name",
            "description",
            "sort_order",
            "is_active",
            "services_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "services_count"]

    def _tenant(self):
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            tenant = getattr(getattr(request, "_request", None), "tenant", None)
        return tenant

    def validate_name(self, value):
        tenant = self._tenant() or getattr(self.instance, "tenant", None)
        if not tenant:
            raise serializers.ValidationError("Tenant scoping is required.")

        queryset = ServiceCategory.objects.filter(tenant=tenant, name__iexact=value)
        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError(
                "A category with this name already exists for this tenant."
            )
        return value

    def create(self, validated_data):
        tenant = self._tenant()
        if not tenant:
            raise serializers.ValidationError({"tenant": "Tenant scoping is required."})
        return ServiceCategory.objects.create(tenant=tenant, **validated_data)


class ServiceSerializer(serializers.ModelSerializer):
    """Read/write serializer for services and optional staff assignment."""

    category_name = serializers.CharField(source="category.name", read_only=True)
    assigned_staff = serializers.SerializerMethodField()
    assigned_staff_ids = serializers.PrimaryKeyRelatedField(
        queryset=StaffMember.objects.all(),
        many=True,
        required=False,
        write_only=True,
    )

    class Meta:
        model = Service
        fields = [
            "id",
            "name",
            "description",
            "category",
            "category_name",
            "booking_policy",
            "price",
            "duration_minutes",
            "currency",
            "buffer_before_minutes",
            "buffer_after_minutes",
            "is_active",
            "sort_order",
            "assigned_staff",
            "assigned_staff_ids",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "category_name",
            "assigned_staff",
            "created_at",
            "updated_at",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tenant = self._tenant()
        if tenant:
            self.fields["category"].queryset = ServiceCategory.objects.filter(
                tenant=tenant
            )
            self.fields["booking_policy"].queryset = BookingPolicy.objects.filter(
                tenant=tenant
            )
        else:
            self.fields["category"].queryset = ServiceCategory.objects.none()
            self.fields["booking_policy"].queryset = BookingPolicy.objects.none()

    def _tenant(self):
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            tenant = getattr(getattr(request, "_request", None), "tenant", None)
        return tenant

    def get_assigned_staff(self, obj):
        links = obj.assigned_staff.filter(is_active=True).select_related("staff_member")
        return [
            {
                "id": link.staff_member_id,
                "display_name": link.staff_member.display_name,
                "link_id": link.pk,
            }
            for link in links
        ]

    def validate_price(self, value):
        if value <= Decimal(0):
            raise serializers.ValidationError("Price must be greater than zero.")
        return value

    def validate_duration_minutes(self, value):
        if value <= 0:
            raise serializers.ValidationError("Duration must be greater than zero.")
        return value

    def validate(self, attrs):
        tenant = self._tenant()
        if not tenant:
            raise serializers.ValidationError({"tenant": "Tenant scoping is required."})

        category = attrs.get("category")
        if category and category.tenant_id != tenant.pk:
            raise serializers.ValidationError(
                {"category": "Service category must belong to this tenant."}
            )

        booking_policy = attrs.get("booking_policy")
        if booking_policy and booking_policy.tenant_id != tenant.pk:
            raise serializers.ValidationError(
                {"booking_policy": "Booking policy must belong to this tenant."}
            )

        staff_members = attrs.get("assigned_staff_ids", [])
        invalid_staff = [
            staff.pk for staff in staff_members if staff.tenant_id != tenant.pk
        ]
        if invalid_staff:
            raise serializers.ValidationError(
                {"assigned_staff_ids": "Assigned staff must belong to this tenant."}
            )

        return attrs

    def create(self, validated_data):
        tenant = self._tenant()
        staff_members = validated_data.pop("assigned_staff_ids", [])
        service = Service.objects.create(tenant=tenant, **validated_data)
        self._sync_staff(service, staff_members)
        return service

    def update(self, instance, validated_data):
        staff_members = validated_data.pop("assigned_staff_ids", None)
        service = super().update(instance, validated_data)
        if staff_members is not None:
            self._sync_staff(service, staff_members)
        return service

    @staticmethod
    def _sync_staff(service, staff_members):
        desired_ids = {staff.pk for staff in staff_members}

        if desired_ids:
            service.assigned_staff.exclude(staff_member_id__in=desired_ids).update(
                is_active=False
            )
        else:
            service.assigned_staff.update(is_active=False)

        for staff in staff_members:
            ServiceStaff.objects.update_or_create(
                service=service,
                staff_member=staff,
                defaults={"is_active": True},
            )
