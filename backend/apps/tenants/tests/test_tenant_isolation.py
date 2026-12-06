"""Tenant isolation tests: prove that two tenants cannot access each other's data.

These tests are the **primary verification** of tenant isolation rules introduced
in TASK 007 and TASK 008. They use django-db and pytest to exercise the
real ORM layer so no test can accidentally rely on incomplete mocks.

Critical rule documented in docs/architecture/tenant-isolation.md:
  *Never* use ``Location.objects.get(id=location_id)`` in tenant-scoped logic.
  The safe pattern is always::

      Location.objects.get(id=location_id, tenant=tenant)

These tests verify exactly that cross-tenant leakage does not happen — either by
direct ORM or through the queryset helpers we provide.
"""

import pytest

# Re-import for test use:
from apps.tenants.models import Location, Tenant


class TestTwoTenantsCannotAccessEachOther:
    """Base tenant isolation — two tenants must never share data."""

    @pytest.mark.django_db
    def test_locations_are_tenant_scoped(self):
        t1, _ = Tenant.objects.get_or_create(slug="isol-t1", defaults={"name": "T1"})
        t2, _ = Tenant.objects.get_or_create(slug="isol-t2", defaults={"name": "T2"})

        Location.objects.create(name="Loc 1", tenant=t1)
        Location.objects.create(name="Loc 2", tenant=t2)

        assert t1.locations.count() == 1
        assert t2.locations.count() == 1
        assert t1.locations.first().name != t2.locations.first().name

    @pytest.mark.django_db
    def test_safe_location_get_does_not_leak(self):
        t1, _ = Tenant.objects.get_or_create(slug="isol-t3", defaults={"name": "T3"})
        t2, _ = Tenant.objects.get_or_create(slug="isol-t4", defaults={"name": "T4"})

        loc1 = Location.objects.create(name="A", tenant=t1)
        Location.objects.create(name="B", tenant=t2)

        # Safe scoped lookup — works:
        from apps.tenants.querysets import safe_location_get
        assert safe_location_get(loc1.pk, t1).pk == loc1.pk

        # Scoped lookup for the *wrong* tenant raises TenantMissing (fail-closed):
        from apps.tenants.exceptions import TenantMissing

        with pytest.raises(TenantMissing):
            safe_location_get(loc1.pk, t2)


class TestScoperByTenantHelper:
    """verify that ``scoper_by_tenant()`` always filters."""

    @pytest.mark.django_db
    def test_scoper_filters_to_requested_tenant(self):
        from apps.tenants.querysets import scoped_by_tenant

        t1, _ = Tenant.objects.get_or_create(slug="iso-t5", defaults={"name": "T5"})
        t2, _ = Tenant.objects.get_or_create(slug="iso-t6", defaults={"name": "T6"})

        Location.objects.create(name="S1", tenant=t1)
        t1_loc_ids = set(t1.locations.values_list("pk", flat=True))
        assert len(t1_loc_ids) == 1

        t2.loc_ids_before = list(t2.locations.values_list("pk", flat=True))
        assert len(loc_by_tenant := list(scoped_by_tenant(t1).values_list("pk", flat=True))) == 1
        assert loc_by_tenant[0] in t1_loc_ids

    @pytest.mark.django_db
    def test_scoper_returns_empty_for_tenant_with_no_locations(self):
        from apps.tenants.querysets import scoped_by_tenant

        empty_t, _ = Tenant.objects.get_or_create(slug="iso-empty", defaults={"name": "Empty"})
        assert list(scoped_by_tenant(empty_t).values_list("pk", flat=True)) == []


class TestMembershipDenialWithoutActiveContext:
    """A user with no active membership cannot access tenant resources."""

    @pytest.mark.django_db
    def test_no_active_membership_denies_access(self):
        from apps.tenants.context import (
            MembershipRequired,
            require_active_membership,
            set_tenant_context,
        )

        t, _ = Tenant.objects.get_or_create(slug="iso-denied", defaults={"name": "Denied"})
        # No membership created at all.
        set_tenant_context(t)  # context only

        with pytest.raises(MembershipRequired):
            require_active_membership()


class TestLocationIsolationAcrossQueryHelpers:
    """Exhaustive test of location isolation via the queryset helpers."""

    @pytest.mark.django_db
    def test_queryset_helper_does_not_leak_locations(self):
        t1, _ = Tenant.objects.get_or_create(slug="iso-q1", defaults={"name": "Q T1"})
        t2, _ = Tenant.objects.get_or_create(slug="iso-q2", defaults={"name": "Q T2"})

        # Each creates multiple locations (stress the filter).
        for i in range(5):
            Location.objects.create(name=f"t1-{i}", tenant=t1)
        for i in range(7):
            Location.objects.create(name=f"t2-{i}", tenant=t2)

        from apps.tenants.querysets import scoped_by_tenant

        q1_locations = list(scoped_by_tenant(t1).values_list("pk", flat=True))
        q2_locations = list(scoped_by_tenant(t2).values_list("pk", flat=True))

        # These sets must be disjoint.
        assert not set(q1_locations) & set(q2_locations)
        assert len(q1_locations) == 5
        assert len(q2_locations) == 7
