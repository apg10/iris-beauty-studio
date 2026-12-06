"""Tests for tenant-scoped locations and tenant settings APIs."""

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.tenants.models import Location, Tenant, TenantStatus


class LocationAndSettingsAPITestCase(APITestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop",
            slug="main-shop",
            legal_name="Main Shop LLC",
            contact_email="hello@main.test",
            timezone="America/New_York",
            currency="USD",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="other-shop",
            legal_name="Other Shop LLC",
            timezone="America/Chicago",
            currency="USD",
        )

        self.location = Location.objects.create(
            tenant=self.tenant,
            name="Downtown",
            address="123 Main St",
            phone="555-0100",
            timezone="America/New_York",
        )
        self.other_location = Location.objects.create(
            tenant=self.other_tenant,
            name="Uptown",
            address="456 Other St",
            timezone="America/Chicago",
        )

        self.owner = self._user("owner@example.com")
        self.manager = self._user("manager@example.com")
        self.barber = self._user("barber@example.com")
        self.invited = self._user("invited@example.com")
        self.disabled = self._user("disabled@example.com")

        self._membership(self.owner, RoleChoices.OWNER)
        self._membership(self.manager, RoleChoices.MANAGER)
        self._membership(self.barber, RoleChoices.BARBER)
        self._membership(
            self.invited,
            RoleChoices.MANAGER,
            status_value=TenantMemberStatus.INVITED,
        )
        self._membership(
            self.disabled,
            RoleChoices.MANAGER,
            status_value=TenantMemberStatus.DISABLED,
        )

    def _user(self, email):
        return get_user_model().objects.create_user(email=email, password="password123")

    def _membership(self, user, role, status_value=TenantMemberStatus.ACTIVE):
        return TenantMembership.objects.create(
            tenant=self.tenant,
            user=user,
            role=role,
            status=status_value,
        )

    def _authenticate(self, user, tenant=None):
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str((tenant or self.tenant).pk))

    def test_anonymous_requests_are_denied(self):
        locations_response = self.client.get("/api/locations/")
        settings_response = self.client.get("/api/tenant/settings/")

        self.assertEqual(locations_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(settings_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_tenant_context_is_denied(self):
        user_without_membership = self._user("nomembership@example.com")
        self.client.force_login(user_without_membership)

        locations_response = self.client.get("/api/locations/")
        settings_response = self.client.get("/api/tenant/settings/")

        self.assertEqual(locations_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(settings_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_inactive_memberships_are_denied(self):
        for user in (self.invited, self.disabled):
            self.client.logout()
            self._authenticate(user)

            locations_response = self.client.get("/api/locations/")
            settings_response = self.client.get("/api/tenant/settings/")

            self.assertEqual(locations_response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(settings_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_can_create_location_and_payload_tenant_is_ignored(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/locations/",
            {
                "name": "West Side",
                "address": "789 West St",
                "phone": "555-0199",
                "timezone": "America/Los_Angeles",
                "tenant": self.other_tenant.pk,
                "tenant_id": self.other_tenant.pk,
            },
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        location = Location.objects.get(pk=response.data["id"])
        self.assertEqual(location.tenant, self.tenant)
        self.assertEqual(location.name, "West Side")

    def test_manager_can_patch_location(self):
        self._authenticate(self.manager)

        response = self.client.patch(
            f"/api/locations/{self.location.pk}/",
            {"name": "Downtown Updated", "phone": "555-0111"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.location.refresh_from_db()
        self.assertEqual(self.location.name, "Downtown Updated")
        self.assertEqual(self.location.phone, "555-0111")

    def test_barber_can_read_locations_and_settings_but_not_write(self):
        self._authenticate(self.barber)

        locations_read = self.client.get("/api/locations/")
        settings_read = self.client.get("/api/tenant/settings/")
        location_write = self.client.post(
            "/api/locations/",
            {"name": "Unauthorized", "timezone": "UTC"},
        )
        settings_write = self.client.patch(
            "/api/tenant/settings/",
            {"name": "Unauthorized"},
        )

        self.assertEqual(locations_read.status_code, status.HTTP_200_OK)
        self.assertEqual(settings_read.status_code, status.HTTP_200_OK)
        self.assertEqual(location_write.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(settings_write.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_location_list_and_detail_are_isolated(self):
        self._authenticate(self.owner)

        list_response = self.client.get("/api/locations/")
        detail_response = self.client.get(f"/api/locations/{self.other_location.pk}/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        ids = {item["id"] for item in list_response.data}
        self.assertIn(self.location.pk, ids)
        self.assertNotIn(self.other_location.pk, ids)
        self.assertEqual(detail_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_location_delete_soft_deactivates(self):
        self._authenticate(self.owner)

        response = self.client.delete(f"/api/locations/{self.location.pk}/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.location.refresh_from_db()
        self.assertFalse(self.location.is_active)
        self.assertTrue(Location.objects.filter(pk=self.location.pk).exists())

    def test_location_put_is_not_allowed(self):
        self._authenticate(self.owner)

        response = self.client.put(
            f"/api/locations/{self.location.pk}/",
            {"name": "No Put", "timezone": "UTC"},
        )

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_location_timezone_must_be_valid_iana_name(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/locations/",
            {"name": "Invalid TZ", "timezone": "Not/AZone"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("timezone", response.data)

    def test_owner_can_read_and_patch_safe_tenant_settings(self):
        self._authenticate(self.owner)

        read_response = self.client.get("/api/tenant/settings/")
        patch_response = self.client.patch(
            "/api/tenant/settings/",
            {
                "name": "Main Shop Updated",
                "legal_name": "Main Shop Updated LLC",
                "contact_email": "ops@main.test",
                "contact_phone": "555-0200",
                "timezone": "America/Puerto_Rico",
                "currency": "eur",
            },
        )

        self.assertEqual(read_response.status_code, status.HTTP_200_OK)
        self.assertEqual(read_response.data["name"], "Main Shop")
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK, patch_response.data)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.name, "Main Shop Updated")
        self.assertEqual(self.tenant.legal_name, "Main Shop Updated LLC")
        self.assertEqual(self.tenant.contact_email, "ops@main.test")
        self.assertEqual(self.tenant.contact_phone, "555-0200")
        self.assertEqual(self.tenant.timezone, "America/Puerto_Rico")
        self.assertEqual(self.tenant.currency, "EUR")

    def test_manager_can_patch_tenant_settings(self):
        self._authenticate(self.manager)

        response = self.client.patch(
            "/api/tenant/settings/",
            {"contact_phone": "555-0300"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.contact_phone, "555-0300")

    def test_tenant_settings_payload_cannot_change_sensitive_fields(self):
        self._authenticate(self.owner)

        response = self.client.patch(
            "/api/tenant/settings/",
            {
                "name": "Safe Change",
                "slug": "hijacked-slug",
                "status": TenantStatus.SUSPENDED,
                "tenant_id": self.other_tenant.pk,
                "role": RoleChoices.OWNER,
                "memberships": [],
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.name, "Safe Change")
        self.assertEqual(self.tenant.slug, "main-shop")
        self.assertEqual(self.tenant.status, TenantStatus.ACTIVE)

    def test_tenant_settings_validate_timezone_and_currency(self):
        self._authenticate(self.owner)

        timezone_response = self.client.patch(
            "/api/tenant/settings/",
            {"timezone": "Not/AZone"},
        )
        currency_response = self.client.patch(
            "/api/tenant/settings/",
            {"currency": "US12"},
        )

        self.assertEqual(timezone_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("timezone", timezone_response.data)
        self.assertEqual(currency_response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("currency", currency_response.data)

    def test_tenant_settings_put_is_not_allowed(self):
        self._authenticate(self.owner)

        response = self.client.put(
            "/api/tenant/settings/",
            {"name": "No Put"},
        )

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
