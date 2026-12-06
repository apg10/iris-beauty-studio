"""HTTP tests for the tenant-scoped read-only admin payment API (TASK-020F1)."""

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient


class AdminPaymentAPIFilterTests(TestCase):
    """Validate filter query params return 400 for invalid values before hitting DB."""

    def setUp(self):
        self.client = APIClient()

    def authenticate_owner_with_tenant(self, tenant):
        from django.contrib.auth import get_user_model

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.tenants.models import Tenant

        user = get_user_model().objects.create_user(email="f@f.test", password="sec")
        t = tenant or Tenant.objects.create(name="FT", slug="ft", legal_name="FT LLC")
        TenantMembership.objects.create(tenant=t, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str(t.pk))

    def test_invalid_status_filter_returns_400(self):
        from apps.tenants.models import Tenant
        tenant = Tenant.objects.create(name="FT1", slug="ft1", legal_name="FT1 LLC")
        self.authenticate_owner_with_tenant(tenant)
        resp = self.client.get(f"/api/admin/payments/?status={status.HTTP_200_OK}")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_context_type_filter_returns_400(self):
        from apps.tenants.models import Tenant
        tenant = Tenant.objects.create(name="FT2", slug="ft2", legal_name="FT2 LLC")
        self.authenticate_owner_with_tenant(tenant)
        resp = self.client.get("/api/admin/payments/?context_type=INVALID_CTX")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_provider_filter_returns_400(self):
        from apps.tenants.models import Tenant
        tenant = Tenant.objects.create(name="FT3", slug="ft3", legal_name="FT3 LLC")
        self.authenticate_owner_with_tenant(tenant)
        resp = self.client.get("/api/admin/payments/?provider=INVALID_PROV")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class AdminPaymentListAPIFilterTests(TestCase):
    """Test that valid filter values actually narrow results."""

    def setUp(self):
        from decimal import Decimal

        from django.contrib.auth import get_user_model

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.payments.models import Payment
        from apps.tenants.models import Tenant

        self.owner = get_user_model().objects.create_user(email="pfl@pfl.test", password="sec")
        self.tenant = Tenant.objects.create(name="PFL", slug="pfl", legal_name="PFL LLC")
        TenantMembership.objects.create(tenant=self.tenant, user=self.owner, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
        Payment.objects.bulk_create([
            Payment(tenant=self.tenant, context_type=Payment.ContextType.BOOKING, context_id=1,
                    payment_purpose=Payment.Purpose.DEPOSIT, provider=Payment.Provider.STRIPE,
                    amount=Decimal("10.00"), currency="USD", status=Payment.Status.SUCCEEDED),
            Payment(tenant=self.tenant, context_type=Payment.ContextType.ORDER, context_id=2,
                    payment_purpose=Payment.Purpose.ORDER_PAYMENT, provider=Payment.Provider.CASH,
                    amount=Decimal("20.00"), currency="USD", status=Payment.Status.PENDING),
            Payment(tenant=self.tenant, context_type=Payment.ContextType.BOOKING, context_id=3,
                    payment_purpose=Payment.Purpose.FULL_PAYMENT, provider=Payment.Provider.MANUAL,
                    amount=Decimal("30.00"), currency="USD", status=Payment.Status.FAILED),
        ])
        self.client = APIClient()
        self.client.force_login(self.owner)
        self.client.credentials(HTTP_X_TENANT_ID=str(self.tenant.pk))

    def test_status_filter_narrows_results(self):
        resp = self.client.get("/api/admin/payments/?status=SUCCEEDED")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["status"], "SUCCEEDED")

    def test_context_type_filter_narrows_results(self):
        resp = self.client.get("/api/admin/payments/?context_type=ORDER")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["context_type"], "ORDER")

    def test_provider_filter_narrows_results(self):
        resp = self.client.get("/api/admin/payments/?provider=CASH")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["provider"], "CASH")

    def test_no_filter_returns_all_tenant_payments(self):
        resp = self.client.get("/api/admin/payments/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 3)


class AdminPaymentListAccessTests(TestCase):
    """OWNER/MANAGER/BARBER role-based access on list endpoint."""

    def setUp(self):
        from decimal import Decimal

        from django.contrib.auth import get_user_model

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.payments.models import Payment
        from apps.tenants.models import Tenant

        # Create tenants and members for each role
        self.tenant_a = Tenant.objects.create(name="TenantA", slug="tenant-a", legal_name="TA LLC")
        self.tenant_b = Tenant.objects.create(name="TenantB", slug="tenant-b", legal_name="TB LLC")
        User = get_user_model()
        self.owner = User.objects.create_user(email="owner@pay.test", password="sec")
        self.manager = User.objects.create_user(email="mgr@pay.test", password="sec")
        self.barber = User.objects.create_user(email="brb@pay.test", password="sec")

        TenantMembership.objects.create(tenant=self.tenant_a, user=self.owner, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
        TenantMembership.objects.create(tenant=self.tenant_a, user=self.manager, role=RoleChoices.MANAGER, status=TenantMemberStatus.ACTIVE)
        TenantMembership.objects.create(tenant=self.tenant_a, user=self.barber, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE)

        # Add a payment to tenant_a
        self.payment = Payment.objects.create(
            tenant=self.tenant_a,
            context_type=Payment.ContextType.BOOKING,
            context_id=10,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("15.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
        )
        # Add a cross-tenant payment to tenant_b (should NOT appear in tenant_a's list)
        self.cross_payment = Payment.objects.create(
            tenant=self.tenant_b,
            context_type=Payment.ContextType.ORDER,
            context_id=20,
            payment_purpose=Payment.Purpose.ORDER_PAYMENT,
            provider=Payment.Provider.CASH,
            amount=Decimal("12.00"),
            currency="USD",
            status=Payment.Status.PENDING,
        )

    def authenticate(self, user):
        self.client = APIClient()
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str(self.tenant_a.pk))

    def test_owner_can_list_tenant_payments(self):
        self.authenticate(self.owner)
        resp = self.client.get("/api/admin/payments/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Only one payment in tenant_a
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["id"], self.payment.pk)

    def test_manager_can_list_tenant_payments(self):
        self.authenticate(self.manager)
        resp = self.client.get("/api/admin/payments/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 1)

    def test_barber_gets_403(self):
        self.authenticate(self.barber)
        resp = self.client.get("/api/admin/payments/")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_payment_excluded_from_list(self):
        """A payment belonging to another tenant must never appear in the list."""
        self.authenticate(self.owner)
        resp = self.client.get("/api/admin/payments/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        ids_in_response = [p["id"] for p in resp.data]
        self.assertNotIn(self.cross_payment.pk, ids_in_response)


class AdminPaymentDetailAccessTests(TestCase):
    """Tenant-scoped detail endpoint and cross-tenant isolation."""

    def setUp(self):
        from decimal import Decimal

        from django.contrib.auth import get_user_model

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.payments.models import Payment
        from apps.tenants.models import Tenant

        self.tenant_a = Tenant.objects.create(name="DetA", slug="det-a", legal_name="DetA LLC")
        self.tenant_b = Tenant.objects.create(name="DetB", slug="det-b", legal_name="DetB LLC")
        User = get_user_model()
        self.owner = User.objects.create_user(email="downer@pay.test", password="sec")
        self.barber = User.objects.create_user(email="dbrb@pay.test", password="sec")

        TenantMembership.objects.create(tenant=self.tenant_a, user=self.owner, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
        TenantMembership.objects.create(tenant=self.tenant_a, user=self.barber, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE)

        self.payment = Payment.objects.create(
            tenant=self.tenant_a,
            context_type=Payment.ContextType.BOOKING,
            context_id=30,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("25.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
        )
        self.cross_payment = Payment.objects.create(
            tenant=self.tenant_b,
            context_type=Payment.ContextType.ORDER,
            context_id=40,
            payment_purpose=Payment.Purpose.ORDER_PAYMENT,
            provider=Payment.Provider.CASH,
            amount=Decimal("12.00"),
            currency="USD",
            status=Payment.Status.PENDING,
        )

    def authenticate(self, user):
        self.client = APIClient()
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str(self.tenant_a.pk))

    def test_owner_can_retrieve_own_tenant_payment_detail(self):
        self.authenticate(self.owner)
        resp = self.client.get(f"/api/admin/payments/{self.payment.pk}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["id"], self.payment.pk)

    def test_cross_tenant_detail_returns_404(self):
        self.authenticate(self.owner)
        resp = self.client.get(f"/api/admin/payments/{self.cross_payment.pk}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class PaymentResponseSanityTests(TestCase):
    """Verify response fields and security invariants."""

    def setUp(self):
        from decimal import Decimal

        from django.contrib.auth import get_user_model

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.payments.models import Payment
        from apps.tenants.models import Tenant

        self.tenant = Tenant.objects.create(name="SanityT", slug="sanity-t", legal_name="ST LLC")
        User = get_user_model()
        self.owner = User.objects.create_user(email="sowner@pay.test", password="sec")
        TenantMembership.objects.create(tenant=self.tenant, user=self.owner, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)

        self.payment = Payment.objects.create(
            tenant=self.tenant,
            context_type=Payment.ContextType.BOOKING,
            context_id=50,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("50.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
            provider_payment_id="pi_test123",
            provider_client_secret="cs_secret_value",
            metadata={"key": "val"},
        )

    def test_response_does_not_include_provider_client_secret(self):
        """provider_client_secret must never be serialized in the admin response."""
        from rest_framework.test import APIClient
        client = APIClient()
        client.force_login(self.owner)
        client.credentials(HTTP_X_TENANT_ID=str(self.tenant.pk))

        resp = client.get("/api/admin/payments/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for item in resp.data:
            self.assertNotIn("provider_client_secret", item)

    def test_unauthenticated_request_rejected(self):
        """Unauthenticated requests must not see payment data."""
        from rest_framework.test import APIClient
        client = APIClient()
        response = client.get("/api/admin/payments/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
