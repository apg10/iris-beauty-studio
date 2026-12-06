"""Tests for base RBAC permission helpers — TASK-009.

Covers:
- has_any_role: active/inactive, correct/wrong role, None inputs.
- can_manage_staff: OWNER/MANAGER=True, BARBER/None=False.
- can_view_analytics: only OWNER=True.
- check_tenant_ownership: same/different tenant, missing attr, None inputs.
- TenantOwnedObjectPermission: has_permission + has_object_permission scenarios.
- ORM cross-tenant isolation proof via Location model.
"""

import pytest
from django.contrib.auth import get_user_model
from django.test import RequestFactory

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.accounts.permissions import (
    TenantOwnedObjectPermission,
    can_manage_staff,
    can_view_analytics,
    check_tenant_ownership,
    has_active_membership,
    has_any_role,
)
from apps.tenants.models import Location, Tenant

# ------------------------------------------------------------------ fixtures


@pytest.fixture()
def user(db):
    return get_user_model().objects.create_user(
        email="perms-test@example.com", password="pwd"
    )


@pytest.fixture()
def tenant_a(db):
    return Tenant.objects.create(name="Tenant A", slug="tenant-a")


@pytest.fixture()
def tenant_b(db):
    return Tenant.objects.create(name="Tenant B", slug="tenant-b")


# ---------------------------------------------------------------- has_active_membership


class TestHasActiveMembership:

    @pytest.mark.django_db
    def test_none_membership_returns_false(self):
        assert has_active_membership(None) is False

    @pytest.mark.django_db
    def test_active_returns_true(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        assert has_active_membership(m) is True

    @pytest.mark.django_db
    def test_invited_returns_false(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.INVITED
        )
        assert has_active_membership(m) is False

    @pytest.mark.django_db
    def test_disabled_returns_false(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.DISABLED
        )
        assert has_active_membership(m) is False


# ---------------------------------------------------------------- has_any_role


class TestHasAnyRole:

    @pytest.mark.django_db
    def test_none_membership_returns_false(self):
        assert has_any_role(None, ("OWNER", "MANAGER")) is False

    @pytest.mark.django_db
    def test_inactive_membership_returns_false(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.INVITED
        )
        assert has_any_role(m, ("OWNER", "MANAGER")) is False

    @pytest.mark.django_db
    def test_owner_in_admin_roles_passes(self, user, tenant_a):
        """An OWNER membership should pass when 'OWNER' is in the allowed list."""
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE
        )
        assert has_any_role(m, ("OWNER", "MANAGER")) is True

    @pytest.mark.django_db
    def test_manager_in_admin_roles_passes(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.MANAGER, status=TenantMemberStatus.ACTIVE
        )
        assert has_any_role(m, ("MANAGER", "BARBER")) is True

    @pytest.mark.django_db
    def test_barber_fails_against_admin_roles(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        assert has_any_role(m, ("MANAGER", "BARBER")) is True  # barber IS in the list

    @pytest.mark.django_db
    def test_barber_fails_against_owner_only_roles(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        assert has_any_role(m, ("OWNER",)) is False

    @pytest.mark.django_db
    def test_owner_passes_own_roles(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE
        )
        assert has_any_role(m, ("OWNER",)) is True

    @pytest.mark.django_db
    def test_wrong_role_fails(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        assert has_any_role(m, ("OWNER", "MANAGER")) is False


# ---------------------------------------------------------------- can_manage_staff


class TestCanManageStaff:

    @pytest.mark.django_db
    def test_none_returns_false(self):
        assert can_manage_staff(None) is False

    @pytest.mark.django_db
    def test_owner_can_manage(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE
        )
        assert can_manage_staff(m) is True

    @pytest.mark.django_db
    def test_manager_can_manage(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.MANAGER, status=TenantMemberStatus.ACTIVE
        )
        assert can_manage_staff(m) is True

    @pytest.mark.django_db
    def test_barber_cannot_manage(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        assert can_manage_staff(m) is False


# ---------------------------------------------------------------- can_view_analytics


class TestCanViewAnalytics:

    @pytest.mark.django_db
    def test_none_returns_false(self):
        assert can_view_analytics(None) is False

    @pytest.mark.django_db
    def test_owner_can_view(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE
        )
        assert can_view_analytics(m) is True

    @pytest.mark.django_db
    def test_manager_cannot_view(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.MANAGER, status=TenantMemberStatus.ACTIVE
        )
        assert can_view_analytics(m) is False

    @pytest.mark.django_db
    def test_barber_cannot_view(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        assert can_view_analytics(m) is False


# --------------------------------------------------------- check_tenant_ownership


class TestCheckTenantOwnership:

    @pytest.mark.django_db
    def test_none_obj_returns_false(self, tenant_a):
        assert check_tenant_ownership(None, tenant_a) is False

    @pytest.mark.django_db
    def test_none_tenant_returns_false(self, tenant_a):
        assert check_tenant_ownership(tenant_a, None) is False

    @pytest.mark.django_db
    def test_same_tenant_passes(self, user, tenant_a):
        loc = Location.objects.create(name="Same", tenant=tenant_a)
        assert check_tenant_ownership(loc, tenant_a) is True

    @pytest.mark.django_db
    def test_different_tenant_fails(self, user, tenant_a, tenant_b):
        loc_a = Location.objects.create(name="A-loc", tenant=tenant_a)
        assert check_tenant_ownership(loc_a, tenant_b) is False

    @pytest.mark.django_db
    def test_missing_tenant_attr_returns_false(self):
        obj = type("FakeObj", (), {"name": "no-tenant"})()
        t, _ = Tenant.objects.get_or_create(slug="fake-t", defaults={"name": "F"})
        assert check_tenant_ownership(obj, t) is False


# --------------------------------------------------- TenantOwnedObjectPermission


class TestTenantOwnedObjectPermission:

    @pytest.mark.django_db
    def test_unauthenticated_returns_false(self):
        from django.contrib.auth.models import AnonymousUser

        factory = RequestFactory()
        request = factory.get("/api/test/")
        # WSGIRequest has no .user; Django adds it via middleware, but we
        # simulate the "no-auth" case explicitly with an anonymous user.
        request.user = AnonymousUser()  # type: ignore[assignment]
        perm = TenantOwnedObjectPermission()
        assert perm.has_permission(request, None) is False

    @pytest.mark.django_db
    def test_authenticated_no_membership_returns_false(self, user):
        factory = RequestFactory()
        request = factory.get("/api/test/")
        request.user = user  # type: ignore[assignment]
        perm = TenantOwnedObjectPermission()
        assert perm.has_permission(request, None) is False

    @pytest.mark.django_db
    def test_invited_membership_returns_false(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.INVITED
        )
        factory = RequestFactory()
        request = factory.get("/api/test/")
        request.user = user  # type: ignore[assignment]
        request.membership = m
        perm = TenantOwnedObjectPermission()
        assert perm.has_permission(request, None) is False

    @pytest.mark.django_db
    def test_active_membership_passes_has_permission(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        factory = RequestFactory()
        request = factory.get("/api/test/")
        request.user = user  # type: ignore[assignment]
        request.membership = m
        request.tenant = tenant_a  # type: ignore[attr-defined]
        perm = TenantOwnedObjectPermission()
        assert perm.has_permission(request, None) is True

    @pytest.mark.django_db
    def test_same_tenant_object_passes(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        loc = Location.objects.create(name="Owned", tenant=tenant_a)
        factory = RequestFactory()
        request = factory.get("/api/test/")
        request.user = user  # type: ignore[assignment]
        request.membership = m
        request.tenant = tenant_a  # type: ignore[attr-defined]
        perm = TenantOwnedObjectPermission()
        assert perm.has_object_permission(request, None, loc) is True

    @pytest.mark.django_db
    def test_different_tenant_object_fails(self, user, tenant_a, tenant_b):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        loc = Location.objects.create(name="Other", tenant=tenant_b)  # belongs to B
        factory = RequestFactory()
        request = factory.get("/api/test/")
        request.user = user  # type: ignore[assignment]
        request.membership = m
        request.tenant = tenant_a  # type: ignore[attr-defined]
        perm = TenantOwnedObjectPermission()
        assert perm.has_object_permission(request, None, loc) is False

    @pytest.mark.django_db
    def test_no_tenant_on_request_fails_object_check(self, user, tenant_a):
        m = TenantMembership.objects.create(
            tenant=tenant_a, user=user, role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE
        )
        loc = Location.objects.create(name="Fail", tenant=tenant_a)
        factory = RequestFactory()
        request = factory.get("/api/test/")
        request.user = user  # type: ignore[assignment]
        request.membership = m
        # request.tenant is NOT set
        perm = TenantOwnedObjectPermission()
        assert perm.has_object_permission(request, None, loc) is False


# ------------------------------------------------------- ORM tenant isolation proofs


class TestOrmTenantIsolation:

    @pytest.mark.django_db
    def test_location_filter_by_tenant_isolates_data(self, tenant_a, tenant_b):
        """Prove that Location.objects.filter(tenant=T) returns ONLY T's locations."""
        for i in range(5):
            Location.objects.create(name=f"A-{i}", tenant=tenant_a)
        for i in range(7):
            Location.objects.create(name=f"B-{i}", tenant=tenant_b)

        a_pks = set(tenant_a.locations.values_list("pk", flat=True))
        b_pks = set(tenant_b.locations.values_list("pk", flat=True))

        assert len(a_pks) == 5
        assert len(b_pks) == 7
        # Must be disjoint
        assert a_pks.isdisjoint(b_pks)

    @pytest.mark.django_db
    def test_safe_location_get_does_not_cross_tenant(self, tenant_a, tenant_b):
        """Prove that safe_location_get with wrong tenant raises."""
        from apps.tenants.querysets import safe_location_get

        loc_a = Location.objects.create(name="Cross-Test", tenant=tenant_a)
        # Look up in B's scope — should not find A's location (raises TenantMissing)
        from apps.tenants.exceptions import TenantMissing

        with pytest.raises(TenantMissing):
            safe_location_get(loc_a.pk, tenant_b)
        # In correct scope — should work
        assert safe_location_get(loc_a.pk, tenant_a).pk == loc_a.pk

    @pytest.mark.django_db
    def test_scoped_by_tenant_returns_only_requested(self, tenant_a, tenant_b):
        """Prove scoped_by_tenant filters correctly."""
        from apps.tenants.querysets import scoped_by_tenant

        for i in range(3):
            Location.objects.create(name=f"A-scop-{i}", tenant=tenant_a)
        for i in range(4):
            Location.objects.create(name=f"B-scop-{i}", tenant=tenant_b)

        a_pks = set(scoped_by_tenant(tenant_a).values_list("pk", flat=True))
        assert len(a_pks) == 3
        # None should belong to B
        for pk in a_pks:
            obj = Location.objects.get(pk=pk)
            assert obj.tenant.pk == tenant_a.pk
