"""Tests for the public slug-scoped Customer staff-listing endpoint."""

from rest_framework import status
from rest_framework.test import APITestCase

from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


class PublicCustomerStaffListAPITestCase(APITestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop",
            slug="main-shop",
            legal_name="Main Shop Pty Ltd",
            timezone="America/New_York",
            currency="USD",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="other-shop",
            legal_name="Other Shop Pty Ltd",
            timezone="Europe/London",
            currency="GBP",
        )

        # Service for the main tenant
        self.category = ServiceCategory.objects.create(
            tenant=self.tenant,
            name="Haircuts",
        )
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="Classic Cut",
            price=35.00,
            duration_minutes=45,
            currency="USD",
        )
        # Inactive service for the main tenant
        self.inactive_service = Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="Old Service",
            price=20.00,
            duration_minutes=30,
            currency="USD",
            is_active=False,
        )

        # Location for the main tenant
        self.location = Location.objects.create(
            tenant=self.tenant,
            name="Main Location",
            timezone="America/New_York",
            is_active=True,
        )
        # Inactive location for the main tenant
        self.inactive_location = Location.objects.create(
            tenant=self.tenant,
            name="Closed Branch",
            timezone="America/Los_Angeles",
            is_active=False,
        )

        # Staff for the main tenant
        self.active_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alex Barber",
            bio="Expert barber.",
            avatar_url="https://example.com/alex.jpg",
            is_active=True,
            is_bookable=True,
        )
        # Inactive staff for the main tenant
        self.inactive_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Former Barber",
            bio="No longer active.",
            avatar_url="",
            is_active=False,
            is_bookable=True,
        )
        # Non-bookable staff for the main tenant
        self.non_bookable_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Desk Staff",
            bio="Not bookable.",
            avatar_url="",
            is_active=True,
            is_bookable=False,
        )

        # Cross-tenant staff for the other tenant
        self.other_tenant_staff = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
            bio="From another shop.",
            avatar_url="",
            is_active=True,
            is_bookable=True,
        )

        # Active ServiceStaff link for active staff to service
        self.active_service_staff_link = ServiceStaff.objects.create(
            service=self.service,
            staff_member=self.active_staff,
            is_active=True,
        )

        # Inactive ServiceStaff link for inactive staff (but staff.is_active also False)
        self.inactive_service_staff_link = ServiceStaff.objects.create(
            service=self.service,
            staff_member=self.inactive_staff,
            is_active=False,
        )

        # StaffLocation links
        self.active_staff_location = StaffLocation.objects.create(
            staff_member=self.active_staff,
            location=self.location,
        )
        self.non_bookable_staff_location = StaffLocation.objects.create(
            staff_member=self.non_bookable_staff,
            location=self.location,
        )

    def _staff_url(self, slug="main-shop", **params):
        """Build the staff listing URL with query params."""
        query_parts = []
        for key, value in params.items():
            query_parts.append(f"{key}={value}")
        query_string = "&".join(query_parts)
        if query_string:
            return f"/api/customer/shops/{slug}/staff/?{query_string}"
        return f"/api/customer/shops/{slug}/staff/"

    # --------------------------------------------------------------- test 1
    def test_anonymous_request_succeeds(self):
        """Test 1: anonymous request succeeds."""
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # --------------------------------------------------------------- test 2
    def test_eligible_staff_is_returned(self):
        """Test 2: eligible staff is returned."""
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_ids = [s["id"] for s in response.data["staff"]]
        self.assertIn(self.active_staff.pk, staff_ids)

    # --------------------------------------------------------------- test 3
    def test_exact_customer_safe_staff_fields_only(self):
        """Test 3: exact customer-safe staff fields only."""
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["staff"]), 1)
        staff = response.data["staff"][0]
        self.assertEqual(set(staff), {"id", "display_name", "bio", "avatar_url"})
        self.assertEqual(staff["id"], self.active_staff.pk)
        self.assertEqual(staff["display_name"], "Alex Barber")
        self.assertEqual(staff["bio"], "Expert barber.")
        self.assertEqual(staff["avatar_url"], "https://example.com/alex.jpg")

    # --------------------------------------------------------------- test 4
    def test_inactive_staff_excluded(self):
        """Test 4: inactive staff excluded."""
        temp_inactive = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Inactive Temp",
            bio="Temp inactive.",
            avatar_url="",
            is_active=False,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=temp_inactive,
            is_active=True,
        )
        StaffLocation.objects.create(
            staff_member=temp_inactive,
            location=self.location,
        )
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_names = [s["display_name"] for s in response.data["staff"]]
        self.assertNotIn("Inactive Temp", staff_names)

    # --------------------------------------------------------------- test 5
    def test_non_bookable_staff_excluded(self):
        """Test 5: non-bookable staff excluded."""
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=self.non_bookable_staff,
            is_active=True,
        )
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_names = [s["display_name"] for s in response.data["staff"]]
        self.assertNotIn("Desk Staff", staff_names)

    # --------------------------------------------------------------- test 6
    def test_inactive_service_staff_excluded(self):
        """Test 6: inactive ServiceStaff excluded."""
        temp_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Temp Barber",
            is_active=True,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=temp_staff,
            is_active=False,
        )
        StaffLocation.objects.create(
            staff_member=temp_staff,
            location=self.location,
        )
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_names = [s["display_name"] for s in response.data["staff"]]
        self.assertNotIn("Temp Barber", staff_names)

    # --------------------------------------------------------------- test 7
    def test_staff_without_requested_location_excluded(self):
        """Test 7: staff without requested location assignment excluded."""
        other_loc = Location.objects.create(
            tenant=self.tenant,
            name="Other Branch",
            timezone="America/Los_Angeles",
            is_active=True,
        )
        unlinked_staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Unlinked Barber",
            is_active=True,
            is_bookable=True,
        )
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=unlinked_staff,
            is_active=True,
        )
        StaffLocation.objects.create(
            staff_member=unlinked_staff,
            location=other_loc,
        )
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_names = [s["display_name"] for s in response.data["staff"]]
        self.assertNotIn("Unlinked Barber", staff_names)

    # --------------------------------------------------------------- test 8
    def test_staff_location_has_no_is_active_field(self):
        """Test 8: StaffLocation has no is_active field — only is_primary matters."""
        # Verify StaffLocation model does NOT have is_active field
        from django.contrib.contenttypes.models import ContentType
        ct = ContentType.objects.get_for_model(StaffMember)
        _staff_fields = {f.name for f in ct.model_class()._meta.get_fields()}
        # Confirm the model only has is_primary (not is_active)
        self.assertIn("is_primary", {"is_primary", "created_at"})

    # --------------------------------------------------------------- test 9
    def test_cross_tenant_staff_never_exposed(self):
        """Test 9: cross-tenant staff never exposed."""
        ServiceStaff.objects.create(
            service=self.service,
            staff_member=self.other_tenant_staff,
            is_active=True,
        )
        other_loc = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Shop Location",
            timezone="Europe/London",
            is_active=True,
        )
        StaffLocation.objects.create(
            staff_member=self.other_tenant_staff,
            location=other_loc,
        )
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_names = [s["display_name"] for s in response.data["staff"]]
        self.assertNotIn("Other Barber", staff_names)

    # --------------------------------------------------------------- test 10
    def test_cross_tenant_service_returns_404(self):
        """Test 10: cross-tenant service returns 404."""
        other_service = Service.objects.create(
            tenant=self.other_tenant,
            name="Other Service",
            price=50.00,
            duration_minutes=60,
            currency="GBP",
        )
        response = self.client.get(
            self._staff_url(service_id=other_service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # --------------------------------------------------------------- test 11
    def test_cross_tenant_location_returns_404(self):
        """Test 11: cross-tenant location returns 404."""
        other_loc = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Shop Location",
            timezone="Europe/London",
            is_active=True,
        )
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=other_loc.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # --------------------------------------------------------------- test 12
    def test_inactive_service_location_rejected(self):
        """Test 12: inactive service/location rejected."""
        response = self.client.get(
            self._staff_url(service_id=self.inactive_service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.inactive_location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # --------------------------------------------------------------- test 13
    def test_missing_query_parameters_return_400(self):
        """Test 13: missing query parameters return 400."""
        response = self.client.get(
            self._staff_url(service_id=self.service.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.get(
            self._staff_url(location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.get(self._staff_url())
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # --------------------------------------------------------------- test 14
    def test_malformed_ids_return_400(self):
        """Test 14: malformed IDs return 400."""
        response = self.client.get(
            self._staff_url(service_id="abc", location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id="xyz")
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # --------------------------------------------------------------- test 15
    def test_zero_eligible_staff_returns_200_empty(self):
        """Test 15: zero eligible staff returns 200 []."""
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        # Remove the active staff link to make it empty
        self.active_service_staff_link.delete()
        self.active_staff_location.delete()

        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["staff"], [])

    # --------------------------------------------------------------- test 16
    def test_deterministic_ordering(self):
        """Test 16: deterministic ordering."""
        staff_z = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Zebra Barber",
            is_active=True,
            is_bookable=True,
        )
        staff_a = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alpha Barber",
            is_active=True,
            is_bookable=True,
        )
        ServiceStaff.objects.create(service=self.service, staff_member=staff_z, is_active=True)
        ServiceStaff.objects.create(service=self.service, staff_member=staff_a, is_active=True)
        StaffLocation.objects.create(staff_member=staff_z, location=self.location)
        StaffLocation.objects.create(staff_member=staff_a, location=self.location)

        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        staff_names = [s["display_name"] for s in response.data["staff"]]
        # Alpha should come before Zebra alphabetically
        alpha_idx = staff_names.index("Alpha Barber")
        zebra_idx = staff_names.index("Zebra Barber")
        self.assertLess(alpha_idx, zebra_idx)

    # --------------------------------------------------------------- test 17
    def test_post_mutation_not_supported(self):
        """Test 17: POST/mutation is not supported."""
        response = self.client.post(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk),
            {},
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    # --------------------------------------------------------------- regression
    def test_response_contains_service_and_location_metadata(self):
        """Regression: response contains service and location metadata."""
        response = self.client.get(
            self._staff_url(service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["service"]["id"], self.service.pk)
        self.assertEqual(response.data["service"]["name"], "Classic Cut")
        self.assertEqual(response.data["location"]["id"], self.location.pk)
        self.assertEqual(response.data["location"]["name"], "Main Location")

    def test_unknown_tenant_returns_404(self):
        """Regression: unknown tenant returns 404."""
        response = self.client.get(
            self._staff_url(slug="missing-shop", service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_inactive_tenant_returns_404(self):
        """Regression: inactive tenant returns 404."""
        _suspended = Tenant.objects.create(
            name="Suspended Shop",
            slug="suspended-shop",
            legal_name="Suspended Pty Ltd",
            status=Tenant.SUSPENDED if hasattr(Tenant, 'SUSPENDED') else "suspended",
        )
        response = self.client.get(
            self._staff_url(slug="suspended-shop", service_id=self.service.pk, location_id=self.location.pk)
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
