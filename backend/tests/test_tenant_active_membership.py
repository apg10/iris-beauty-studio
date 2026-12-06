"""TASK-008 — Tenant Context And Active Membership Resolution Tests.

Covers: authenticated user with active membership, invited/disabled memberships,
unscoped requests without tenant hint, and multi-tenant resolution paths.
"""

from typing import Any

import pytest
from django.http import HttpResponse
from django.test import RequestFactory


class TestTenantMiddlewareActiveMembership:
    """Validate that TenantMiddleware only exposes context on ACTIVE memberships."""

    def test_active_membership_exposes_context(self, active_member_request):
        from apps.tenants.middleware import TenantMiddleware

        response = HttpResponse()
        middleware = TenantMiddleware(get_response=lambda r: response)

        result = middleware(active_member_request)  # type: ignore[arg-type]

        assert result is response          # passthrough
        req = active_member_request        # modified in-place
        assert req.tenant is not None      # context exposed
        assert req.membership is not None
        assert req.role == "BARBER"         # role from membership (created as BARBER in fixture)

    def test_unscoped_auth_request_no_tenant(self, unscoped_request):
        from apps.tenants.middleware import TenantMiddleware

        response = HttpResponse()
        middleware = TenantMiddleware(get_response=lambda r: response)

        result = middleware(unscoped_request)  # type: ignore[arg-type]

        assert result is response
        req = unscoped_request
        assert req.tenant is None            # no membership → fail-closed
        assert req.membership is None
        assert req.role is None

    def test_membership_status_is_none_when_inactive_user(self, db_tenant, db_user_inactive):
        """Inactive user should NOT get context even with membership."""
        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.tenants.middleware import TenantMiddleware

        TenantMembership.objects.create(
            tenant=db_tenant,
            user=db_user_inactive,
            role=RoleChoices.BARBER,
            status=TenantMemberStatus.ACTIVE,
        )

        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.user = db_user_inactive          # type: ignore[assignment]
        req.META["HTTP_X_TENANT_ID"] = str(db_tenant.pk)  # dev hint

        response = HttpResponse()
        middleware = TenantMiddleware(get_response=lambda r: response)
        result = middleware(req)             # type: ignore[arg-type]

        assert result is response
        assert req.tenant is None            # no context — fail-closed for inactive user


class TestTenantMiddlewareMembershipStatuses:
    """Each membership status maps to the correct behavior."""

    def test_invited_membership_does_not_expose_context(self, db_tenant, invited_membership):
        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.user = invited_membership.user  # type: ignore[assignment]
        req.META["HTTP_X_TENANT_ID"] = str(db_tenant.pk)

        response = HttpResponse()
        from apps.tenants.middleware import TenantMiddleware
        middleware = TenantMiddleware(get_response=lambda r: response)
        middleware(req)                       # type: ignore[arg-type]

        assert req.tenant is None            # INVITED → fail-closed
        assert req.membership is None

    def test_disabled_membership_does_not_expose_context(self, db_tenant, disabled_membership):
        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.user = disabled_membership.user  # type: ignore[assignment]
        req.META["HTTP_X_TENANT_ID"] = str(db_tenant.pk)

        response = HttpResponse()
        from apps.tenants.middleware import TenantMiddleware
        middleware = TenantMiddleware(get_response=lambda r: response)
        middleware(req)                       # type: ignore[arg-type]

        assert req.tenant is None            # DISABLED → fail-closed
        assert req.membership is None


class TestTenantMiddlewareHintPaths:
    """Test hint resolution paths before membership validation."""

    @pytest.fixture(autouse=True)
    def enable_debug_hints(self, settings):
        settings.DEBUG = True

    def test_x_tenant_id_valid(self):
        """Valid X-Tenant-ID should return integer ID."""
        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.META["HTTP_X_TENANT_ID"] = "42"

        result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
        assert result == 42

    def test_x_tenant_id_invalid(self):
        """Invalid X-Tenant-ID should return None."""
        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.META["HTTP_X_TENANT_ID"] = "banana"  # not an int

        result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
        assert result is None

    def test_x_subdomain_valid(self, db_tenant):
        """Valid subdomain should resolve to tenant ID."""
        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.META["HTTP_X_SUBDOMAIN"] = "test-barbershop"  # exact slug match

        result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
        assert result == db_tenant.pk  # type: ignore[union-attr]

    def test_x_subdomain_none_when_no_match(self, db):
        """Subdomain that matches no tenant returns None."""
        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")
        req.META["HTTP_X_SUBDOMAIN"] = "nonexistent-shop-xyz"

        result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
        assert result is None

    def test_no_x_subdomain_returns_none(self):
        """Missing subdomain header returns None."""
        from apps.tenants.middleware import TenantMiddleware

        factory = RequestFactory()
        req = factory.get("/api/v1/tenants/")  # no SUBDOMAIN header

        result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
        assert result is None


class TestActiveMembershipSlowPath:
    """Test slow-path resolution when X-Tenant-ID is NOT provided."""

    def test_slow_path_first_active_on_user(self, db_user, active_membership):
        """When no hint, middleware picks first active membership of user."""
        from apps.tenants.middleware import TenantMiddleware

        response = HttpResponse()
        middleware = TenantMiddleware(get_response=lambda r: response)

        factory = RequestFactory()
        req = factory.get("/api/v1/members/")  # NO X-Tenant-ID hint
        req.user = db_user                     # type: ignore[assignment]
        # no subdomain, no tenant ID ← slow path

        middleware(req)                         # type: ignore[arg-type]

        assert req.tenant is not None          # resolved via slow-path membership scan
        assert req.tenant.pk == active_membership.tenant.pk  # type: ignore[attr-defined]
        assert req.membership is not None
        assert req.role == "BARBER"            # matches role on the membership

    def test_slow_path_no_active_membership(self, db_user, db_tenant):
        """User has memberships but none ACTIVE → context stays cleared."""
        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )
        from apps.tenants.middleware import TenantMiddleware

        # Create a non-active membership only (INVITED) — no ACTIVE ones exist.
        TenantMembership.objects.create(
            tenant=db_tenant,
            user=db_user,
            role=RoleChoices.BARBER,
            status=TenantMemberStatus.INVITED,  # ← not active
        )

        factory = RequestFactory()
        req = factory.get("/api/v1/members/")
        req.user = db_user                     # type: ignore[assignment]

        response = HttpResponse()
        middleware = TenantMiddleware(get_response=lambda r: response)
        middleware(req)                         # type: ignore[arg-type]

        assert req.tenant is None              # no active memberships → fail-closed


class TestTenantContextLifecycle:
    """Validate context installation and cleanup across request boundaries."""

    def test_context_persists_within_request(self, active_member_request):
        """While processing a request, context should be available."""
        from apps.tenants.middleware import TenantMiddleware

        captured_ctx = {}

        def check(ctx: dict[str, Any]) -> None:
            """Capture context for verification."""
            tenant, membership = ctx
            assert tenant is not None
            assert membership is not None
            captured_ctx["tenant"] = tenant
            captured_ctx["membership"] = membership

        response = HttpResponse()

        def get_with_context(req):
            middleware_obj = TenantMiddleware(lambda r: response)
            tenant, membership = middleware_obj._resolve_active_membership(  # type: ignore[arg-type]
                middleware_obj._hint_tenant_from_request(req), req.user
            )
            check((tenant, membership))
            return response

        middleware_with_check = TenantMiddleware(get_with_context)
        middleware_with_check(active_member_request)  # type: ignore[arg-type]

        assert captured_ctx.get("tenant") is not None
        assert captured_ctx.get("membership") is not None


class TestMembershipStatusChoices:
    """Validate status choices exist and are correct."""

    def test_tenant_member_status_choices(self, db_tenant):
        from apps.accounts.models import TenantMemberStatus

        statuses = {s[0]: s[1] for s in TenantMemberStatus.choices}
        assert "ACTIVE" in statuses
        assert "INVITED" in statuses
        assert "DISABLED" in statuses
        assert statuses["ACTIVE"] == "Active"
        assert statuses["INVITED"] == "Invited"
        assert statuses["DISABLED"] == "Disabled"
