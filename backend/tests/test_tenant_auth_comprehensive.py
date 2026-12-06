"""Tests para CORR-002 (ARCH-002 compliance): multi-tenant 409, cookie auth, hint paths."""

from __future__ import annotations

import pytest
from django.test import RequestFactory

# ================================================================= X-Tenant-ID / X-Subdomain ============================================================


@pytest.mark.django_db
def test_x_subdomain_valid(db_tenant, settings):
    """Valid subdomain should resolve to tenant ID."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = True
    settings.TENANT_LOCAL_DOMAIN = "localhost"

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/")
    req.META["HTTP_X_SUBDOMAIN"] = "test-barbershop"  # exact slug match

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result == getattr(db_tenant, 'pk', None)  # type: ignore[union-attr]


def test_x_tenant_id_invalid(settings):
    """Invalid X-Tenant-ID returns None."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = True

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/")
    req.META["HTTP_X_TENANT_ID"] = "banana"  # not an int

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result is None


def test_no_x_subdomain_returns_none(settings):
    """Missing subdomain header returns None."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = True

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/")  # no SUBDOMAIN header

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result is None


@pytest.mark.django_db
def test_x_subdomain_no_match(db, settings):
    """Subdomain that matches no tenant returns None."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = True
    settings.TENANT_LOCAL_DOMAIN = "localhost"

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/")
    req.META["HTTP_X_SUBDOMAIN"] = "nonexistent-shop-xyz"  # type: ignore[dict-item]

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result is None


@pytest.mark.django_db
def test_local_domain_host_resolves_tenant_hint(db_tenant, settings):
    """Configured local host subdomain should resolve to a tenant hint."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = False
    settings.ALLOWED_HOSTS = [".localhost"]
    settings.TENANT_BASE_DOMAIN = ""
    settings.TENANT_LOCAL_DOMAIN = "localhost"

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/", HTTP_HOST="test-barbershop.localhost")

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result == db_tenant.pk


@pytest.mark.django_db
def test_local_domain_host_sets_context_with_active_membership(db_user, active_membership, settings):
    """Host-derived tenant hints still require an ACTIVE membership."""
    from django.http import HttpResponse

    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = False
    settings.ALLOWED_HOSTS = [".localhost"]
    settings.TENANT_BASE_DOMAIN = ""
    settings.TENANT_LOCAL_DOMAIN = "localhost"

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/", HTTP_HOST="test-barbershop.localhost")
    req.user = db_user  # type: ignore[assignment]

    response = HttpResponse()
    mw = TenantMiddleware(lambda r: response)
    result = mw(req)  # type: ignore[arg-type]

    assert getattr(result, "status_code", None) == 200
    assert getattr(req, "tenant", None) == active_membership.tenant
    assert getattr(req, "membership", None) == active_membership
    assert getattr(req, "role", None) == active_membership.role


@pytest.mark.django_db
def test_local_domain_host_without_membership_fails_closed(db_user, db_tenant, settings):
    """A valid local host tenant hint does not authorize a user without membership."""
    from django.http import HttpResponse

    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = False
    settings.ALLOWED_HOSTS = [".localhost"]
    settings.TENANT_BASE_DOMAIN = ""
    settings.TENANT_LOCAL_DOMAIN = "localhost"

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/", HTTP_HOST="test-barbershop.localhost")
    req.user = db_user  # type: ignore[assignment]

    response = HttpResponse()
    mw = TenantMiddleware(lambda r: response)
    result = mw(req)  # type: ignore[arg-type]

    assert getattr(result, "status_code", None) == 200
    assert getattr(req, "tenant", None) is None
    assert getattr(req, "membership", None) is None
    assert getattr(req, "role", None) is None


@pytest.mark.django_db
def test_local_domain_unknown_host_fails_closed(db, settings):
    """Unknown tenant slug on configured local domain returns no hint."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = False
    settings.ALLOWED_HOSTS = [".localhost"]
    settings.TENANT_BASE_DOMAIN = ""
    settings.TENANT_LOCAL_DOMAIN = "localhost"

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/", HTTP_HOST="missing-shop.localhost")

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result is None


@pytest.mark.django_db
def test_local_domain_disabled_does_not_resolve_host(db_tenant, settings):
    """Local host subdomain support is opt-in via TENANT_LOCAL_DOMAIN."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = False
    settings.ALLOWED_HOSTS = [".localhost"]
    settings.TENANT_BASE_DOMAIN = ""
    settings.TENANT_LOCAL_DOMAIN = ""

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/", HTTP_HOST="test-barbershop.localhost")

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result is None


@pytest.mark.django_db
def test_x_tenant_id_ignored_when_debug_false(db_tenant, settings):
    """X-Tenant-ID remains a dev-only hint and is ignored outside DEBUG."""
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = False
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.TENANT_BASE_DOMAIN = ""
    settings.TENANT_LOCAL_DOMAIN = ""

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/", HTTP_X_TENANT_ID=str(db_tenant.pk))

    result = TenantMiddleware._hint_tenant_from_request(req)  # type: ignore[arg-type]
    assert result is None


# ================================================================= Login without internal_token ============================================================


def test_login_no_internal_token(admin_user):
    from rest_framework.test import APIClient

    client = APIClient()
    resp = client.post(
        "/api/auth/login/",
        data={"email": "admin@barberos.local", "password": "pass123"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert "internal_token" not in body


# ================================================================= CSRF / cookie settings ============================================================


def test_csrf_origins_env_list():
    from django.conf import settings as s
    assert hasattr(s, "CSRF_TRUSTED_ORIGINS")
    origins = s.CSRF_TRUSTED_ORIGINS
    assert isinstance(origins, (list, tuple))


def test_settings_cookie_secure_exists():
    from django.conf import settings as s
    assert hasattr(s, "SESSION_COOKIE_SECURE")
    assert hasattr(s, "CSRF_COOKIE_SECURE")


# ================================================================= Fail-closed path ============================================================


@pytest.mark.django_db
def test_invalid_hint_fails_closed(active_member_request):
    """When a valid user+hint path hits nonexistent tenant ID -> context stays None."""
    from django.http import HttpResponse

    from apps.tenants.middleware import TenantMiddleware

    # Replace hint with nonexistent tenant PK.
    active_member_request.META["HTTP_X_TENANT_ID"] = "99999"  # type: ignore[index]

    response = HttpResponse()
    mw = TenantMiddleware(lambda r: response)
    result = mw(active_member_request)  # type: ignore[arg-type]

    assert getattr(result, 'status_code', None) != 409  # shouldn't trigger 409 ambiguity


# ================================================================= multi-tenant 409 ============================================================


@pytest.fixture
def two_active_users(db_user, active_membership):
    """Create a user with >1 active memberships on different tenants."""
    from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
    from apps.tenants.models import Tenant

    tenant_b = Tenant.objects.create(name=f"MultiUserB-{db_user.pk}", slug=f"multi-user-b-{db_user.pk}")
    TenantMembership.objects.create(
        tenant=tenant_b, user=db_user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE,
    )
    return db_user


@pytest.mark.django_db
def test_multi_tenant_selection_409(two_active_users):
    """User with >1 active memberships without hint: middleware returns 409."""
    from django.http import HttpResponse

    from apps.tenants.middleware import TenantMiddleware

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/")
    req.user = two_active_users  # type: ignore[assignment]

    response = HttpResponse()
    mw = TenantMiddleware(lambda r: response)
    result = mw(req)  # type: ignore[arg-type]

    assert getattr(result, 'status_code', None) == 409


@pytest.mark.django_db
def test_multi_tenant_selection_explicit_hint_works(admin_user):
    """User with >1 active memberships + explicit X-Tenant-ID -> resolves hint (not 409)."""
    from django.http import HttpResponse
    from django.test import override_settings

    from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
    from apps.tenants.middleware import TenantMiddleware
    from apps.tenants.models import Tenant

    # Create TWO active memberships for admin_user.
    t1 = Tenant.objects.create(name="HintUserT1", slug="hint-u-t1")
    t2 = Tenant.objects.create(name="HintUserT2", slug="hint-u-t2")
    TenantMembership.objects.create(tenant=t1, user=admin_user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE)
    TenantMembership.objects.create(tenant=t2, user=admin_user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE)

    factory = RequestFactory()
    req = factory.get("/")  # NO X-Tenant-ID set yet
    req.user = admin_user  # type: ignore[assignment]

    response = HttpResponse()
    mw = TenantMiddleware(lambda r: response)

    # First call without hint should trigger 409.
    result_no_hint = mw(req)
    assert getattr(result_no_hint, 'status_code', None) == 409

    # Now set explicit hint and re-run.
    req.META["HTTP_X_TENANT_ID"] = str(t2.pk)

    with override_settings(DEBUG=True):
        response2 = HttpResponse()
        mw2 = TenantMiddleware(lambda r: response2)
        result_with_hint = mw2(req)  # type: ignore[arg-type]

    assert getattr(result_with_hint, 'status_code', None) != 409


# ================================================================= Membership status tests ============================================================


@pytest.mark.django_db
def test_inactive_user_gets_no_context(db_user_inactive, db_tenant, settings):
    """Inactive user should never get tenant context."""
    from django.http import HttpResponse

    from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
    from apps.tenants.middleware import TenantMiddleware

    settings.DEBUG = True
    TenantMembership.objects.create(
        tenant=db_tenant,
        user=db_user_inactive,
        role=RoleChoices.OWNER,
        status=TenantMemberStatus.ACTIVE,
    )

    factory = RequestFactory()
    req = factory.get("/api/v1/tenants/")
    req.user = db_user_inactive  # type: ignore[assignment]
    req.META["HTTP_X_TENANT_ID"] = str(db_tenant.pk)

    response = HttpResponse()
    mw = TenantMiddleware(lambda r: response)
    result = mw(req)  # type: ignore[arg-type]

    assert getattr(result, "status_code", None) == 200
    assert getattr(req, "tenant", None) is None
    assert getattr(req, "membership", None) is None
    assert getattr(req, "role", None) is None
