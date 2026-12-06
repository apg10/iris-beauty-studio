"""Tenant membership resolution helpers.

Do NOT use these functions to grant authorization: the resolved ``tenant_id``
comes from a request hint and must only be used *after* middleware has verified
the user has an active membership on that tenant.

Local convenience
-----------------
For local development only, ``resolve_tenant_from_headers()`` will fall back to
a tenant ID found in an ``X-Tenant-ID`` header so you can test flows without a
real session.  This is *unsafe* for any production environment — the production
trust boundary will be subdomain / session / membership based.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from django.conf import settings as dj_settings

from .exceptions import (
    MembershipInactive,
    MembershipRequired,
    TenantMissing,
)

if TYPE_CHECKING:
    from apps.tenants.models import Membership, Tenant

# Module-level thread-local storage for the current tenant context.
_ctx = threading.local()


def get_tenant_context() -> Tenant | None:
    """Return the currently-resolved tenant from thread-local storage, or None."""
    return getattr(_ctx, "tenant", None)


def get_membership_context() -> Membership | None:
    """Return the currently-resolved membership from thread-local storage, or None."""
    return getattr(_ctx, "membership", None)


def clear_tenant_context():
    """Wipe the current tenant context (useful in tests / middleware teardown)."""
    _ctx.tenant = None  # type: ignore[attr-defined]
    _ctx.membership = None  # type: ignore[attr-defined]


def set_tenant_context(tenant: Tenant | None, membership: Membership | None = None):
    """Store tenant and optional membership in thread-local storage."""
    _ctx.tenant = tenant
    _ctx.membership = membership  # type: ignore[assignment]


def require_active_tenant():
    """Ensure a tenant was resolved, raising TenantMissing if not."""
    tenant = get_tenant_context()
    if tenant is None:
        raise TenantMissing("No tenant active in this request.")
    return tenant


def require_active_membership():
    """Ensure the authenticated user has an ACTIVE membership for the tenant."""
    membership = get_membership_context()
    if membership is None:
        raise MembershipRequired(
            "Authenticated user has no membership for the current tenant."
        )
    from apps.accounts.models import TenantMemberStatus

    if membership.status != TenantMemberStatus.ACTIVE:
        raise MembershipInactive("Membership for this tenant is not ACTIVE.")
    return membership


def require_active_location(location_id: int, *, tenant: Tenant):
    """Look up a location scoped to *tenant*, raising TenantMissing on failure.

    Required safe pattern::

        from .exceptions import TenantMissing

        try:
            location = Location.objects.get(id=location_id, tenant=tenant)
        except Location.DoesNotExist:
            raise TenantMissing("Location does not exist for the current tenant.")
    """
    # The calling code must use Django's ORM filter; this function is a
    # documented convenience that wraps the same pattern.  We provide it here
    # so callers can call ``require_active_location(loc_id, tenant=tenant)``
    # which raises *exactly* TenantMissing when no match is found scoped to
    # the tenant.
    from apps.tenants.models import Location

    try:
        return Location.objects.get(id=location_id, tenant=tenant)  # type: ignore[no-any-return]
    except Location.DoesNotExist:
        raise TenantMissing(
            f"Location {location_id} does not exist for tenant {tenant.pk}."
        )


def resolve_tenant_from_headers(request) -> Tenant | None:
    """Resolve a tenant object *only* from ``X-Tenant-ID`` request header.

    **Local-development convenience only.** Returns None immediately when Django is
    not in DEBUG mode — so X-Tenant-ID cannot leak into production environments.
    Production trust boundary will be subdomain / session / membership-based.

    Returns None for: DEBUG=False, missing header, non-integer values, nonexistent tenant IDs.
    """
    # ✅ H3 FIX: Gate to DEBUG only — never expose tenant from headers in production
    if not dj_settings.DEBUG:
        return None

    tenant_header = request.META.get("HTTP_X_TENANT_ID")
    if not tenant_header:
        return None

    # Reject non-integer values immediately to avoid pointless DB access.
    try:
        tenant_id = int(tenant_header)
    except (ValueError, TypeError):
        return None

    from apps.tenants.models import Tenant

    try:
        return Tenant.objects.get(id=tenant_id)
    except (Tenant.DoesNotExist, ValueError):
        return None
