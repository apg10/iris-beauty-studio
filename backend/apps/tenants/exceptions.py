"""Custom exceptions for tenant context resolution."""


class TenantError(Exception):
    """Base exception for all tenant-related failures."""


class TenantMissing(TenantError):
    """Raised when no tenant could be resolved from the request."""


class TenantInactive(TenantError):
    """Raised when the resolved tenant is not in ACTIVE status."""


class MembershipRequired(TenantError):
    """Raised when an authenticated user lacks membership for the requested tenant."""


class MembershipInactive(MembershipRequired):
    """Raised when the user's membership exists but is not ACTIVE."""
