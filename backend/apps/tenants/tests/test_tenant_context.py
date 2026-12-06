"""Tests for tenant queryset helpers.

These are *no-db* and *django-db* tests that verify the queryset helper
API behaves correctly.  The db-dependent isolation scenarios live in
``test_tenant_isolation.py``.
"""

from unittest.mock import MagicMock

import pytest
from django.test import RequestFactory

from apps.tenants import context
from apps.tenants.models import Location, Tenant
from apps.tenants.querysets import (
    safe_location_filter,
    safe_location_get,
    scoped_by_tenant,
)


class TestQuerysetHelpersNoDb:
    """Verify helper function API behavior WITHOUT a database."""

    def test_scoped_by_tenant_returns_queryset(self):
        # Use real unsaved Tenant instance (pk set manually) — no INSERT needed.
        tenant = Tenant(pk=1, name="fake")
        qs = scoped_by_tenant(tenant)
        assert hasattr(qs, "filter")

    def test_safe_location_filter_returns_queryset(self):
        tenant = Tenant(pk=2, name="fake")
        qs = safe_location_filter(tenant)
        assert hasattr(qs, "filter")


class TestSafeLocationGetNoDb:
    """Verify the *no-db* call path of safe_location_get."""

    @pytest.mark.django_db
    def test_raises_tenant_missing_for_nonexistent(self):
        from apps.tenants.exceptions import TenantMissing
        # A nonexistent real-instance PK will not be in the DB; the helper
        # should raise TenantMissing rather than leak DataDoesNotExist.
        tenant = Tenant(pk=9999, name="fake")
        with pytest.raises(TenantMissing):
            safe_location_get(tenant.pk, tenant)


class TestResolveTenantFromHeaders:
    """Validate *proper* X-Tenant-ID header resolution for local dev."""

    @pytest.fixture(autouse=True)
    def enable_debug_hints(self, settings):
        settings.DEBUG = True

    def test_returns_none_when_no_header(self):
        from django.test import RequestFactory
        # No headers set at all.
        factory = RequestFactory()
        request = factory.get("/")  # no extra kwargs → no HTTP_* headers
        result = context.resolve_tenant_from_headers(request)
        assert result is None

    @pytest.mark.django_db
    def test_returns_tenant_when_http_x_tenant_id_header_present(self):
        from apps.tenants.models import Tenant

        tenant = Tenant.objects.create(name="A", slug="tenant-a", legal_name="A LLC")
        factory = RequestFactory()
        # Use HTTP_X_TENANT_ID — how Django translates X-Tenant-ID into META.
        request = factory.get("/", HTTP_X_TENANT_ID=str(tenant.pk))
        result = context.resolve_tenant_from_headers(request)
        assert result is not None
        assert result.pk == tenant.pk

    @pytest.mark.django_db
    def test_returns_none_for_non_integer_header_value(self):

        factory = RequestFactory()
        request = factory.get("/", HTTP_X_TENANT_ID="not-a-number")
        result = context.resolve_tenant_from_headers(request)
        assert result is None

    @pytest.mark.django_db
    def test_returns_none_for_nonexistent_tenant_id(self):
        factory = RequestFactory()
        request = factory.get("/", HTTP_X_TENANT_ID="999999")
        result = context.resolve_tenant_from_headers(request)
        assert result is None


class TestMiddlewareFailureSafety:
    """Verify that middleware failures do *not* crash requests."""

    @pytest.mark.django_db
    def test_middleware_skipped_when_no_user(self):
        from django.test import RequestFactory

        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        request = factory.get("/some-path/")
        # No user attached — middleware should not raise.

        response_will_be_200 = False

        def get_response(request):
            nonlocal response_will_be_200
            assert hasattr(request, "tenant")
            assert request.tenant is None
            response_will_be_200 = True
            return MagicMock(status_code=200)

        middleware = TenantMiddleware(get_response)
        middleware(request)
        assert response_will_be_200

    @pytest.mark.django_db
    def test_middleware_attaches_none_tenant_when_header_missing(self):
        from django.test import RequestFactory

        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        request = factory.get("/some-path/")
        mock_user = MagicMock(spec=["is_authenticated"])
        mock_user.is_authenticated = False  # type: ignore[attr-defined]
        request.user = mock_user

        response_body = None

        def get_response(request):
            nonlocal response_body
            response_body = {"tenant": request.tenant, "membership": request.membership}
            return MagicMock(status_code=200)

        middleware = TenantMiddleware(get_response)
        middleware(request)
        assert response_body is not None
        assert response_body["tenant"] is None
        # membership must also be None when no active context.
        assert not hasattr(response_body["membership"], "_meta") or response_body["membership"] is None


class TestNoCrossTenantAccess:
    """Prove a valid tenant header does NOT authorize access without active membership."""

    @pytest.mark.django_db
    def test_valid_tenant_header_requires_active_membership(self):
        """Even with a correct X-Tenant-ID header, no membership → fail-closed."""
        from django.contrib.auth import get_user_model
        from django.test import RequestFactory

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.tenants.middleware import TenantMiddleware
        from apps.tenants.models import Tenant

        # Setup: two tenants.
        user = get_user_model().objects.create_user(email="noset@example.com", password="p")
        tenant_a, _ = Tenant.objects.get_or_create(
            slug="t-x-a", defaults={"name": "Tenant A", "legal_name": "Tenant A LLC"}
        )
        tenant_b, _ = Tenant.objects.get_or_create(
            slug="t-x-b", defaults={"name": "Tenant B", "legal_name": "Tenant B LLC"}
        )
        Location.objects.create(name="Loc B", tenant=tenant_b)

        # Membership exists but NOT ACTIVE → should still deny.
        TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER,
            status=TenantMemberStatus.INVITED,  # not ACTIVE
        )

        factory = RequestFactory()
        request = factory.get("/", HTTP_X_TENANT_ID=str(tenant_b.pk))
        request.user = user  # authenticated but no active membership for tenant_b

        response_body = {}

        def get_response(req):
            nonlocal response_body
            response_body = {"tenant": req.tenant, "membership": req.membership}
            return MagicMock(status_code=200)

        middleware = TenantMiddleware(get_response)
        middleware(request)

        assert response_body["tenant"] is None
        assert response_body["membership"] is None


class TestActiveMembershipExposesContext:
    """With active membership + valid tenant header → tenant context IS available."""

    @pytest.mark.django_db
    def test_active_membership_exposes_tenant_context(self):
        from django.contrib.auth import get_user_model
        from django.test import RequestFactory

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.tenants.middleware import TenantMiddleware
        from apps.tenants.models import Tenant

        user = get_user_model().objects.create_user(email="active@example.com", password="p")
        tenant_a, _ = Tenant.objects.get_or_create(
            slug="t-active-a", defaults={"name": "Active A", "legal_name": "Active A LLC"}
        )

        # Active membership on tenant_a — this SHOULD expose context.
        TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.MANAGER,
            status=TenantMemberStatus.ACTIVE,
        )

        factory = RequestFactory()
        request = factory.get("/", HTTP_X_TENANT_ID=str(tenant_a.pk))
        request.user = user

        response_body = {}

        def get_response(req):
            nonlocal response_body
            response_body = {"tenant": req.tenant, "membership": req.membership, "role": req.role}
            return MagicMock(status_code=200)

        middleware = TenantMiddleware(get_response)
        middleware(request)

        assert response_body["tenant"] is not None
        assert response_body["tenant"].pk == tenant_a.pk
        assert response_body["membership"] is not None
        assert response_body["role"] == RoleChoices.MANAGER
