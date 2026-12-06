"""Customer-facing request serializer for booking hold creation."""

from django.utils import timezone
from rest_framework import serializers

from apps.services.models import Service, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location

_ALLOWED_FIELDS = frozenset(
    ("service_id", "location_id", "staff_member_id", "start_at")
)

_GUEST_ALLOWED_FIELDS = frozenset(
    (
        "service_id",
        "location_id",
        "staff_member_id",
        "start_at",
        "first_name",
        "last_name",
        "email",
        "phone",
        "customer",
        "idempotency_key",
    )
)


class _StrictContactCharField(serializers.CharField):
    """Reject non-string contact values instead of coercing them."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class _StrictContactEmailField(serializers.EmailField):
    """Validate email syntax without coercing arbitrary JSON values."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class GuestCustomerContactSerializer(serializers.Serializer):
    """Validated nested guest contact payload."""

    first_name = _StrictContactCharField(max_length=150, required=False, allow_blank=True)
    last_name = _StrictContactCharField(max_length=150, required=False, allow_blank=True)
    email = _StrictContactEmailField(max_length=254, required=False, allow_blank=True)
    phone = _StrictContactCharField(max_length=50, required=False, allow_blank=True)


class CustomerBookingHoldRequestSerializer(serializers.Serializer):
    """Validate a customer booking-hold request payload.

    Accepted fields::

        service_id, location_id, staff_member_id, start_at

    All querysets are scoped to the ``tenant`` key in serializer context.
    The serializer rejects every field outside its four-field request contract.
    """

    service_id = serializers.PrimaryKeyRelatedField(
        source="service",
        queryset=Service.objects.none(),
        write_only=True,
    )
    location_id = serializers.PrimaryKeyRelatedField(
        source="location",
        queryset=Location.objects.none(),
        write_only=True,
    )
    staff_member_id = serializers.PrimaryKeyRelatedField(
        source="staff_member",
        queryset=StaffMember.objects.none(),
        write_only=True,
    )
    start_at = serializers.DateTimeField(write_only=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    # -- internal helpers ---------------------------------------------------

    def _get_tenant(self):
        """Return the tenant from context or ``None``."""
        return self.context.get("tenant")

    def run_validation(self, data=None):
        """Check tenant context before any field-level validation."""
        tenant = self._get_tenant()
        if tenant is None:
            raise serializers.ValidationError(
                {"tenant": "Tenant context is required."}
            )
        # Scope querysets now that we know the tenant.
        self.fields["service_id"].queryset = tenant.services.filter(is_active=True)
        self.fields["location_id"].queryset = tenant.locations.filter(is_active=True)
        self.fields["staff_member_id"].queryset = tenant.staff_members.filter(
            is_active=True, is_bookable=True
        )
        return super().run_validation(data)

    allowed_fields = _ALLOWED_FIELDS

    def validate(self, attrs):
        # ---- 1. Tenant context must be present ---------------------------
        tenant = self._get_tenant()
        if tenant is None:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})

        # ---- 2. Reject every unsupported field ----------------------------
        raw_data = getattr(self, "initial_data", {})
        unsupported_fields = sorted(set(raw_data).difference(self.allowed_fields))
        if unsupported_fields:
            field = unsupported_fields[0]
            raise serializers.ValidationError(
                {field: f"Field '{field}' is not accepted."}
            )

        # ---- 3. Timezone-aware start_at ----------------------------------
        start_at = attrs.get("start_at")
        if start_at is not None and timezone.is_naive(start_at):
            raise serializers.ValidationError(
                {"start_at": "start_at must include a timezone."}
            )

        # ---- 4. Staff must be assigned to the selected location ----------
        staff_member = attrs.get("staff_member")
        location = attrs.get("location")
        if (
            staff_member is not None
            and location is not None
            and not StaffLocation.objects.filter(
                staff_member=staff_member,
                location=location,
            ).exists()
        ):
            raise serializers.ValidationError(
                {"staff_member_id": "Staff member is not assigned to this location."}
            )

        # ---- 5. Staff must be actively eligible for the selected service --
        service = attrs.get("service")
        if (
            staff_member is not None
            and service is not None
            and not ServiceStaff.objects.filter(
                service=service,
                staff_member=staff_member,
                is_active=True,
            ).exists()
        ):
            raise serializers.ValidationError(
                {"staff_member_id": "Staff member is not eligible for this service."}
            )

        return attrs


class GuestBookingHoldRequestSerializer(CustomerBookingHoldRequestSerializer):
    """Anonymous hold request; customer contact data is not an authority."""

    first_name = _StrictContactCharField(max_length=150, required=False, allow_blank=True)
    last_name = _StrictContactCharField(max_length=150, required=False, allow_blank=True)
    email = _StrictContactEmailField(max_length=254, required=False, allow_blank=True)
    phone = _StrictContactCharField(max_length=50, required=False, allow_blank=True)
    idempotency_key = serializers.CharField(max_length=255, required=False, allow_blank=True)
    customer = GuestCustomerContactSerializer(required=False, write_only=True)
    allowed_fields = _GUEST_ALLOWED_FIELDS

    def validate(self, attrs):
        attrs = super().validate(attrs)
        nested = attrs.pop("customer", None)
        if nested is not None:
            for field in ("first_name", "last_name", "email", "phone"):
                if field in nested:
                    attrs[field] = nested[field]
        if not (attrs.get("first_name") or attrs.get("last_name") or attrs.get("email") or attrs.get("phone")):
            raise serializers.ValidationError({"customer": "At least one customer contact field is required."})
        return attrs
