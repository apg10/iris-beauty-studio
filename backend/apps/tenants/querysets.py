"""Tenant-scoped queryset helpers.

Every tenant-scoped query **must** filter by ``tenant``.  The helpers below
provide safe entry points — always prefer them over broad ORM calls.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from apps.tenants.models import Location, Tenant


def scoped_by_tenant(tenant: "Tenant") -> "Any":
    """Return a queryset of all ``Location`` objects filtered to *tenant*.

    Example::

        locations = scoped_by_tenant(tenant).all()

    The caller supplies the tenant explicitly; there is no implicit trust.
"""
    from apps.tenants.models import Location
    return Location.objects.filter(tenant=tenant)  # type: ignore[no-any-return]


def safe_location_get(location_id: int, tenant: "Tenant") -> "Location":
    """Look up a single ``Location`` scoped to *tenant* (never broad).

    Safe pattern::

        loc = safe_location_get(42, request.tenant)

    Never call ``Location.objects.get(id=<id>)`` without the tenant filter — it
    is an injection vector for cross-tenant data access.
"""
    from apps.tenants.exceptions import TenantMissing
    from apps.tenants.models import Location

    try:
        return Location.objects.get(id=location_id, tenant=tenant)  # type: ignore[no-any-return]
    except Location.DoesNotExist:
        raise TenantMissing(
            f"Location {location_id} does not exist for tenant {tenant.pk}."
        )


def safe_location_filter(tenant: "Tenant") -> "Any":
    """Delegate to ``scoped_by_tenant(tenant)`` for convenience."""
    return scoped_by_tenant(tenant)
