"""Tests for tenant queryset helpers.

These are *no-db* and *django-db* tests that verify the queryset helper
API behaves correctly.  The db-dependent isolation scenarios live in
``test_tenant_isolation.py``.
"""

import pytest

from apps.tenants.models import Tenant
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
