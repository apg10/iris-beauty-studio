"""Serializers for tenant-scoped location and settings APIs."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework import serializers

from apps.tenants.models import Location, Tenant


def _validate_timezone(value):
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise serializers.ValidationError("Must be a valid IANA timezone name.")
    return value


class LocationSerializer(serializers.ModelSerializer):
    """Read/write serializer for tenant-owned locations."""

    class Meta:
        model = Location
        fields = [
            "id",
            "name",
            "address",
            "phone",
            "timezone",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def _tenant(self):
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            tenant = getattr(getattr(request, "_request", None), "tenant", None)
        return tenant

    def validate_timezone(self, value):
        return _validate_timezone(value)

    def create(self, validated_data):
        tenant = self._tenant()
        if tenant is None:
            raise serializers.ValidationError({"tenant": "Tenant scoping is required."})
        return Location.objects.create(tenant=tenant, **validated_data)


class TenantSettingsSerializer(serializers.ModelSerializer):
    """Safe tenant settings serializer.

    Deliberately excludes slug, status, memberships, role, and any client-owned
    tenant identifier fields.
    """

    class Meta:
        model = Tenant
        fields = [
            "id",
            "name",
            "legal_name",
            "contact_email",
            "contact_phone",
            "timezone",
            "currency",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_timezone(self, value):
        return _validate_timezone(value)

    def validate_currency(self, value):
        normalized = value.upper()
        if len(normalized) != 3 or not normalized.isalpha():
            raise serializers.ValidationError("Must be a three-letter ISO 4217 code.")
        return normalized
