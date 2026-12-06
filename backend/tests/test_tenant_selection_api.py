"""Tests for explicit tenant selection and ambiguity handling."""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.tenants.middleware import TENANT_SELECTOR_SESSION_KEY
from apps.tenants.models import Tenant


class TenantSelectionAPITest(TestCase):
    def setUp(self):
        self.tenant_a = Tenant.objects.create(
            name="Tenant A",
            slug="tenant-a",
            legal_name="Tenant A LLC",
        )
        self.tenant_b = Tenant.objects.create(
            name="Tenant B",
            slug="tenant-b",
            legal_name="Tenant B LLC",
        )
        self.user = get_user_model().objects.create_user(
            email="multi@example.com",
            password="secret",
        )
        for tenant in (self.tenant_a, self.tenant_b):
            TenantMembership.objects.create(
                tenant=tenant,
                user=self.user,
                role=RoleChoices.OWNER,
                status=TenantMemberStatus.ACTIVE,
            )
        self.client = APIClient()
        self.client.force_login(self.user)

    def test_tenant_required_endpoint_fails_closed_without_selector(self):
        response = self.client.get("/api/services/")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "multiple_tenant_selection_required")

    def test_auth_me_remains_available_without_tenant_selector(self):
        response = self.client.get("/api/auth/me/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["memberships"]), 2)

    def test_selecting_active_tenant_persists_session_selector(self):
        response = self.client.post(
            "/api/preferences/tenant/",
            {"tenant_id": self.tenant_b.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["tenant_id"], self.tenant_b.pk)
        self.assertEqual(self.client.session[TENANT_SELECTOR_SESSION_KEY], self.tenant_b.pk)

    def test_selecting_unavailable_tenant_is_not_allowed(self):
        other_tenant = Tenant.objects.create(
            name="Other Tenant",
            slug="other-tenant",
            legal_name="Other Tenant LLC",
        )

        response = self.client.post(
            "/api/preferences/tenant/",
            {"tenant_id": other_tenant.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 404)
