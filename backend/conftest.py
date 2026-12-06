"""Fixtures for BarberOS backend tests."""

import pytest
from django.contrib.auth import get_user_model
from django.test import RequestFactory

User = get_user_model()


@pytest.fixture
def db_tenant(db):
    """Create a test Tenant in the database."""
    from apps.tenants.models import Tenant

    return Tenant.objects.create(
        name="Test Barbershop",
        slug="test-barbershop",
        legal_name="Test Barbershop LLC",
    )


@pytest.fixture
def admin_user(db):
    """Create the email-only admin user expected by auth endpoint tests."""
    return User.objects.create_user(
        email="admin@barberos.local",
        password="pass123",
        first_name="Admin",
        last_name="User",
        is_staff=True,
    )


@pytest.fixture
def inactive_user(db):
    """Create the inactive user expected by auth endpoint tests."""
    return User.objects.create_user(
        email="inactive@barberos.local",
        password="pass123",
        is_active=False,
    )


@pytest.fixture
def db_user(db):
    """Create a test User in the database."""
    email="dev+test@example.com"
    return User.objects.create(
        email=email,
        first_name="Dev",
        last_name="Test",
    )


@pytest.fixture
def db_user_inactive(db):
    """Create an inactive test User in the database."""
    return User.objects.create(
        email="inactive+test@example.com",
        is_active=False,
    )


@pytest.fixture
def active_membership(db_tenant, db_user):
    """Add a fully-active membership to *db_user* for *db_tenant*."""
    from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus

    return TenantMembership.objects.create(
        tenant=db_tenant,
        user=db_user,
        role=RoleChoices.BARBER,
        status=TenantMemberStatus.ACTIVE,
    )


@pytest.fixture
def invited_membership(db_tenant, db_user):
    """Invited membership (should not grant access)."""
    from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus

    return TenantMembership.objects.create(
        tenant=db_tenant,
        user=db_user,
        role=RoleChoices.MANAGER,
        status=TenantMemberStatus.INVITED,
    )


@pytest.fixture
def disabled_membership(db_tenant, db_user):
    """Disabled membership (should not grant access)."""
    from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus

    return TenantMembership.objects.create(
        tenant=db_tenant,
        user=db_user,
        role=RoleChoices.OWNER,
        status=TenantMemberStatus.DISABLED,
    )


@pytest.fixture
def active_member_request(db, db_user, db_tenant, active_membership):
    """Auth request for a user with ACTIVE membership on the tenant."""
    factory = RequestFactory()
    request = factory.get("/api/v1/tenants/")
    request.user = db_user  # type: ignore[assignment]
    request.META["HTTP_X_TENANT_ID"] = str(db_tenant.pk)  # dev hint
    return request


@pytest.fixture
def unscoped_request(db, db_user):
    """Auth request without any tenant hint."""
    factory = RequestFactory()
    request = factory.get("/api/v1/members/")
    request.user = db_user  # type: ignore[assignment]
    return request
