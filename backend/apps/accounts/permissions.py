"""Base RBAC permission helpers for BarberOS.

Minimal role/constants and membership-checking primitives.
No DRF endpoint logic, no broader policy engine — just small safe helpers
that downstream views can compose with.

Fail-closed by design: any missing / inactive / wrong-role check returns False.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Union

if TYPE_CHECKING:
    from apps.accounts.models import RoleChoices, TenantMembership


# ------------------------------------------------------------------ role constants
ROLE_ADMIN = frozenset({"OWNER", "MANAGER"})
ROLE_OWNER_ONLY = frozenset({"OWNER"})


# ---------------------------------------------------------------- membership checks

RoleLike = Union["RoleChoices", str]
RolesList = Iterable[RoleLike]


def has_active_membership(membership: TenantMembership | None) -> bool:
    """Return True only when *membership* exists and is ACTIVE."""
    if membership is None:
        return False
    return getattr(membership, "status", None) == "ACTIVE"


def has_any_role(
    membership: TenantMembership | None,
    allowed_roles: RolesList,
) -> bool:
    """Check that *membership* is ACTIVE and its role is in *allowed_roles*.

    Fail-closed: None membership, inactive, or wrong-role all return False.
    """
    if membership is None:
        return False
    if not has_active_membership(membership):
        return False

    allowed = {str(r) for r in allowed_roles}
    role_str = str(getattr(membership, "role", ""))
    return role_str in allowed


def can_manage_staff(membership: TenantMembership | None) -> bool:
    """True when membership is ACTIVE and role >= MANAGER (OWNER or MANAGER)."""
    return has_any_role(membership, ("OWNER", "MANAGER"))


def can_view_analytics(membership: TenantMembership | None) -> bool:
    """True only when membership is ACTIVE and role == OWNER."""
    return has_any_role(membership, ("OWNER",))


# ---------------------------- tenant-object ownership helpers

def check_tenant_ownership(obj, tenant) -> bool:
    """Verify that a Django model instance belongs to *tenant*.

    Respects direct ``.tenant`` attribute or ``.tenant_id`` pk lookup.
    Returns False for None inputs or missing attributes (fail-closed).
    """
    if obj is None or tenant is None:
        return False

    tenant_attr = getattr(obj, "tenant", None)
    if tenant_attr is not None:
        return tenant_attr.pk == tenant.pk

    tenant_id_attr = getattr(obj, "tenant_id", None)
    if tenant_id_attr is not None:
        return tenant_id_attr == tenant.pk

    return False


# -------------------- DRF permission class for tenant-owned objects

class TenantOwnedObjectPermission:
    """DRF permission that requires tenant ownership + active membership."""

    message = "You have no access to this tenant's data."

    def has_permission(self, request, view):
        """Require user to be authenticated with an active membership."""
        if not request.user or not request.user.is_authenticated:
            return False
        if getattr(request, "membership", None) is None:
            return False
        return request.membership.status == "ACTIVE"

    def has_object_permission(self, request, view, obj):
        """Require object.tenant == request.tenant."""
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return False
        return check_tenant_ownership(obj, tenant)
