"""Focused tests for CustomerBookingHoldRequestSerializer."""

from datetime import UTC, datetime

from django.test import TestCase
from rest_framework.serializers import ValidationError

from apps.bookings.customer_serializers import CustomerBookingHoldRequestSerializer
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


class _Fixtures:
    """Shared fixture builder for customer booking hold serializer tests."""

    @staticmethod
    def build(tenant=None):
        if tenant is None:
            tenant = Tenant.objects.create(name="Test Shop", slug="test-shop")
        location = Location.objects.create(tenant=tenant, name="Main")
        category = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
        service = Service.objects.create(
            tenant=tenant,
            category=category,
            name="Classic Cut",
            price=15.00,
            duration_minutes=30,
            is_active=True,
        )
        staff = StaffMember.objects.create(
            tenant=tenant,
            display_name="Alex",
            is_active=True,
            is_bookable=True,
        )
        StaffLocation.objects.create(staff_member=staff, location=location)
        ServiceStaff.objects.create(service=service, staff_member=staff, is_active=True)
        return tenant, location, service, staff


class ValidRequestTest(TestCase):
    """Test 1: valid tenant-scoped, location-assigned, service-eligible input passes."""

    def test_valid_request_passes(self):
        tenant, location, service, staff = _Fixtures.build()

        serializer = CustomerBookingHoldRequestSerializer(
            data={
                "service_id": service.pk,
                "location_id": location.pk,
                "staff_member_id": staff.pk,
                "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
            },
            context={"tenant": tenant},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        attrs = serializer.validated_data
        self.assertIsNotNone(attrs["service"])
        self.assertEqual(attrs["service"].pk, service.pk)
        self.assertIsNotNone(attrs["location"])
        self.assertEqual(attrs["location"].pk, location.pk)
        self.assertIsNotNone(attrs["staff_member"])
        self.assertEqual(attrs["staff_member"].pk, staff.pk)
        self.assertIsNotNone(attrs["start_at"])


class MissingTenantTest(TestCase):
    """Test 2: missing tenant context fails closed."""

    def test_missing_tenant_fails_closed(self):
        serializer = CustomerBookingHoldRequestSerializer(
            data={
                "service_id": 1,
                "location_id": 1,
                "staff_member_id": 1,
                "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
            },
            context={},  # no tenant key
        )

        with self.assertRaises(ValidationError) as ctx:
            serializer.is_valid(raise_exception=True)

        error_detail = str(ctx.exception).lower()
        self.assertIn("tenant", error_detail)


class RejectedAndInvalidTest(TestCase):
    """Test 3: subtests for unsupported fields and invalid eligibility."""

    def test_rejected_fields_and_invalid_eligibility(self):
        tenant, location, service, staff = _Fixtures.build()

        # --- 3a. Unsupported customer field rejected ------------------------
        with self.subTest("customer_id_rejected"):
            serializer = CustomerBookingHoldRequestSerializer(
                data={
                    "service_id": service.pk,
                    "location_id": location.pk,
                    "staff_member_id": staff.pk,
                    "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                    "customer_id": 42,
                },
                context={"tenant": tenant},
            )
            with self.assertRaises(ValidationError) as ctx:
                serializer.is_valid(raise_exception=True)
            self.assertIn("customer_id", str(ctx.exception))

        # --- 3b. Unsupported financial fields rejected -----------------------
        with self.subTest("financial_fields_rejected"):
            for field in ("amount", "currency", "due_now", "remaining", "policy"):
                serializer = CustomerBookingHoldRequestSerializer(
                    data={
                        "service_id": service.pk,
                        "location_id": location.pk,
                        "staff_member_id": staff.pk,
                        "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                        field: "bogus",
                    },
                    context={"tenant": tenant},
                )
                with self.assertRaises(ValidationError) as ctx:
                    serializer.is_valid(raise_exception=True)
                self.assertIn(field, str(ctx.exception))

        # --- 3c. Unsupported status / payment fields rejected ----------------
        with self.subTest("status_and_payment_fields_rejected"):
            for field in ("expires_at", "status", "payment_method"):
                serializer = CustomerBookingHoldRequestSerializer(
                    data={
                        "service_id": service.pk,
                        "location_id": location.pk,
                        "staff_member_id": staff.pk,
                        "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                        field: "bogus",
                    },
                    context={"tenant": tenant},
                )
                with self.assertRaises(ValidationError) as ctx:
                    serializer.is_valid(raise_exception=True)
                self.assertIn(field, str(ctx.exception))

        # --- 3d. end_at rejected ---------------------------------------------
        with self.subTest("end_at_rejected"):
            serializer = CustomerBookingHoldRequestSerializer(
                data={
                    "service_id": service.pk,
                    "location_id": location.pk,
                    "staff_member_id": staff.pk,
                    "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                    "end_at": "2026-10-01T10:30:00+00:00",
                },
                context={"tenant": tenant},
            )
            with self.assertRaises(ValidationError) as ctx:
                serializer.is_valid(raise_exception=True)
            self.assertIn("end_at", str(ctx.exception))

        # --- 3e. Staff not assigned to location ------------------------------
        _other_location = Location.objects.create(tenant=tenant, name="Other")
        staff2 = StaffMember.objects.create(
            tenant=tenant, display_name="Bob", is_active=True, is_bookable=True
        )
        ServiceStaff.objects.create(service=service, staff_member=staff2, is_active=True)

        with self.subTest("staff_not_assigned_to_location_rejected"):
            serializer = CustomerBookingHoldRequestSerializer(
                data={
                    "service_id": service.pk,
                    "location_id": location.pk,
                    "staff_member_id": staff2.pk,
                    "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                },
                context={"tenant": tenant},
            )
            with self.assertRaises(ValidationError) as ctx:
                serializer.is_valid(raise_exception=True)
            self.assertIn("staff_member", str(ctx.exception))

        # --- 3f. Arbitrary fields are rejected by the allowlist --------------
        with self.subTest("arbitrary_field_rejected"):
            serializer = CustomerBookingHoldRequestSerializer(
                data={
                    "service_id": service.pk,
                    "location_id": location.pk,
                    "staff_member_id": staff.pk,
                    "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                    "unexpected_control": "bogus",
                },
                context={"tenant": tenant},
            )
            with self.assertRaises(ValidationError) as ctx:
                serializer.is_valid(raise_exception=True)
            self.assertIn("unexpected_control", str(ctx.exception))

        # --- 3g. Staff not eligible for service ------------------------------
        other_service = Service.objects.create(
            tenant=tenant,
            category=ServiceCategory.objects.get(tenant=tenant),
            name="Beard Trim",
            price=10.00,
            duration_minutes=20,
            is_active=True,
        )

        with self.subTest("staff_not_eligible_for_service_rejected"):
            serializer = CustomerBookingHoldRequestSerializer(
                data={
                    "service_id": other_service.pk,
                    "location_id": location.pk,
                    "staff_member_id": staff2.pk,
                    "start_at": datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
                },
                context={"tenant": tenant},
            )
            with self.assertRaises(ValidationError) as ctx:
                serializer.is_valid(raise_exception=True)
            self.assertIn("staff_member", str(ctx.exception))
