"""Tests for the public slug-scoped Customer service catalog endpoint."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import RoleChoices, TenantMembership
from apps.services.models import Service, ServiceCategory
from apps.tenants.models import Location, Tenant, TenantStatus


class PublicCustomerServiceCatalogAPITestCase(APITestCase):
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
        )
        self.suspended_tenant = Tenant.objects.create(
            name="Suspended Shop",
            slug="suspended-shop",
            legal_name="Suspended Shop Pty Ltd",
            status=TenantStatus.SUSPENDED,
        )
        self.category = ServiceCategory.objects.create(
            tenant=self.tenant,
            name="Haircuts",
        )
        self.inactive_category = ServiceCategory.objects.create(
            tenant=self.tenant,
            name="Hidden",
            is_active=False,
        )
        self.active_service = Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="Classic Cut",
            description="A classic haircut.",
            price=Decimal("35.00"),
            duration_minutes=45,
            currency="USD",
            sort_order=1,
        )
        Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="Hidden Service",
            price=Decimal("20.00"),
            duration_minutes=20,
            currency="USD",
            is_active=False,
        )
        Service.objects.create(
            tenant=self.tenant,
            category=self.inactive_category,
            name="Uncategorized Active Service",
            price=Decimal("25.00"),
            duration_minutes=30,
            currency="USD",
            sort_order=2,
        )
        Service.objects.create(
            tenant=self.other_tenant,
            name="Other Tenant Service",
            price=Decimal("99.00"),
            duration_minutes=60,
            currency="USD",
        )
        # Location fixtures for catalog location contract tests.
        self.active_location = Location.objects.create(
            tenant=self.tenant,
            name="Main Shop",
            timezone="America/New_York",
            is_active=True,
        )
        self.inactive_location = Location.objects.create(
            tenant=self.tenant,
            name="Closed Branch",
            timezone="America/Los_Angeles",
            is_active=False,
        )
        self.other_tenant_location = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Tenant Location",
            timezone="Europe/London",
            is_active=True,
        )

    def test_anonymous_active_tenant_returns_only_active_tenant_services(self):
        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["tenant"],
            {
                "slug": "main-shop",
                "name": "Main Shop",
                "timezone": "America/New_York",
                "currency": "USD",
            },
        )
        self.assertEqual(
            [service["name"] for service in response.data["services"]],
            ["Classic Cut", "Uncategorized Active Service"],
        )
        self.assertEqual(
            set(response.data["services"][0]),
            {
                "id",
                "name",
                "description",
                "price",
                "duration_minutes",
                "currency",
                "category_name",
            },
        )
        self.assertEqual(response.data["services"][0]["category_name"], "Haircuts")
        self.assertIsNone(response.data["services"][1]["category_name"])
        self.assertNotIn("legal_name", response.data["tenant"])

    def test_unknown_or_inactive_tenant_is_not_publicly_visible(self):
        for slug in ("missing-shop", "suspended-shop"):
            with self.subTest(slug=slug):
                response = self.client.get(f"/api/customer/shops/{slug}/services/")
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_post_is_not_supported(self):
        response = self.client.post("/api/customer/shops/main-shop/services/", {})

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_authenticated_multi_tenant_user_can_use_public_slug(self):
        user = get_user_model().objects.create_user(
            email="operator@example.com",
            password="password123",
        )
        TenantMembership.objects.create(
            tenant=self.tenant,
            user=user,
            role=RoleChoices.OWNER,
        )
        TenantMembership.objects.create(
            tenant=self.other_tenant,
            user=user,
            role=RoleChoices.OWNER,
        )
        self.client.force_login(user)

        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["tenant"]["slug"], "main-shop")

    # ------------------------------------------------------------------ catalog locations
    def test_active_location_is_returned_in_catalog(self):
        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        location_names = [loc["name"] for loc in response.data["locations"]]
        self.assertIn("Main Shop", location_names)

    def test_response_contains_exactly_customer_safe_location_fields(self):
        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["locations"]), 1)
        loc = response.data["locations"][0]
        self.assertEqual(set(loc), {"id", "name", "timezone"})
        self.assertEqual(loc["id"], self.active_location.pk)
        self.assertEqual(loc["name"], "Main Shop")
        self.assertEqual(loc["timezone"], "America/New_York")

    def test_inactive_location_is_excluded_from_catalog(self):
        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        location_names = [loc["name"] for loc in response.data["locations"]]
        self.assertNotIn("Closed Branch", location_names)

    def test_cross_tenant_location_is_excluded_from_catalog(self):
        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        location_names = [loc["name"] for loc in response.data["locations"]]
        self.assertNotIn("Other Tenant Location", location_names)

    def test_zero_active_locations_returns_empty_array(self):
        Location.objects.filter(tenant=self.tenant).delete()
        Location.objects.create(
            tenant=self.tenant,
            name="Inactive Only",
            timezone="UTC",
            is_active=False,
        )

        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["locations"], [])

    def test_multiple_active_locations_use_deterministic_ordering(self):
        Location.objects.filter(tenant=self.tenant).delete()
        self.active_location = Location.objects.create(
            tenant=self.tenant,
            name="Zebra Shop",
            timezone="America/New_York",
            is_active=True,
        )
        Location.objects.create(
            tenant=self.tenant,
            name="Alpha Shop",
            timezone="America/Los_Angeles",
            is_active=True,
        )

        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        location_names = [loc["name"] for loc in response.data["locations"]]
        self.assertEqual(location_names, ["Alpha Shop", "Zebra Shop"])

    # ---------------------------------------------------------------- regression
    def test_existing_service_catalog_behavior_remains_intact(self):
        response = self.client.get("/api/customer/shops/main-shop/services/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [service["name"] for service in response.data["services"]],
            ["Classic Cut", "Uncategorized Active Service"],
        )
        self.assertNotIn("legal_name", response.data["tenant"])

    def test_unknown_or_inactive_tenant_behavior_remains_intact(self):
        for slug in ("missing-shop", "suspended-shop"):
            with self.subTest(slug=slug):
                response = self.client.get(f"/api/customer/shops/{slug}/services/")
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
