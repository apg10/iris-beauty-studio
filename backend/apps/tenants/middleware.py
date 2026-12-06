"""Tenant context middleware for TASK-008.

Installs ``request.tenant``, ``request.membership``, and ``request.role`` on every
request object **only** when an active membership is verified against the
``TenantMembership`` DB table.  All failure paths leave them as None (fail-closed).

ARCH-002 resolution order (production, DEBUG=False):
    1. ``Host`` subdomain → resolve tenant slug from Host header → lookup membership
    2. Per-session tenant selector cookie (validated against ACTIVE membership)
    3. Single active membership fallback: use it only when exactly one exists;
       return 409 NeedsTenantSelection when >1 active memberships exist.

Dev (DEBUG=True):
    1. ``X-Tenant-ID`` header (dev-only shortcut)
    2. ``X-Subdomain`` hint → lookup by slug
    3. Same slow-path as production.

Trust boundary:
    - Headers are hints only. Middleware ALWAYS requires an ACTIVE
      ``TenantMembership`` record on the DB before setting any context.
    - Even if a header points to a valid tenant, the user must have an active
      membership there.  INVITED / DISABLED memberships never expose context.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from django.conf import settings as dj_settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from .context import clear_tenant_context, set_tenant_context

if TYPE_CHECKING:
    from apps.accounts.models import TenantMembership, User
    from apps.tenants.models import Tenant

_HOST_SUB = re.compile(r"^([^.]+)\.")  # first label of Host header
TENANT_SELECTOR_SESSION_KEY = "selected_tenant_id"
TENANT_SELECTION_PATH = "/api/preferences/tenant/"
TENANT_AMBIGUITY_BYPASS_PATHS = {
    "/api/auth/csrf/",
    "/api/auth/me/",
    "/api/auth/logout/",
    TENANT_SELECTION_PATH,
    "/healthz/",
    "/readyz/",
}
PUBLIC_TENANT_SCOPED_PREFIXES = ("/api/customer/",)


class TenantMiddleware:  # pyright: ignore[reportIncompatibleMethodOverride]
    """Resolve + validate request-time tenant context for authenticated requests."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]):
        self.get_response = get_response

    # ------------------------------------------------------------------ hint layer
    @staticmethod
    def _hint_tenant_from_request(request: HttpRequest) -> int | None:
        """Return a *raw* tenant ID from request hints.

        **Never use this as authorization.**  The returned ID is only used as a
        lookup key into ``TenantMembership`` which MUST pass an ACTIVE check.
        """
        # X-Tenant-ID: dev-only shortcut, never available in production
        if dj_settings.DEBUG:
            header_id = request.META.get("HTTP_X_TENANT_ID")
            if header_id:
                try:
                    return int(header_id)
                except (ValueError, TypeError):
                    pass

            # staging / local subdomain hint  e.g. ``acme-api`` → ``acme``
            sub = request.META.get("HTTP_X_SUBDOMAIN", "") or ""
            if sub:
                from apps.tenants.models import Tenant  # type: ignore[assignment]

                try:
                    return Tenant.objects.filter(slug__iexact=sub[:50]).values_list("pk", flat=True)[0]  # type: ignore[index]
                except (Tenant.DoesNotExist, IndexError):
                    return None

        # Production subdomain from the validated Host header.
        try:
            host = request.get_host().split(":", 1)[0].rstrip(".").lower()
        except Exception:  # noqa: BLE001
            host = ""
        base_domain = (getattr(dj_settings, "TENANT_BASE_DOMAIN", "") or "").strip(".").lower()
        local_domain = (getattr(dj_settings, "TENANT_LOCAL_DOMAIN", "") or "").strip(".").lower()
        host_sub = None
        if base_domain and host.endswith(f".{base_domain}"):
            prefix = host[: -(len(base_domain) + 1)]
            if prefix and "." not in prefix:
                host_sub = _HOST_SUB.match(f"{prefix}.")
        elif local_domain and host != local_domain and host.endswith(f".{local_domain}"):
            # In local mode (e.g. "myshop.localhost"), treat first label as tenant hint.
            prefix = host[: -len(local_domain) - 1]
            if "." not in prefix:
                host_sub = _HOST_SUB.match(f"{prefix}.")
        if host_sub:
            from apps.tenants.models import Tenant  # type: ignore[assignment]

            try:
                return Tenant.objects.filter(slug__iexact=host_sub.group(1)[:50]).values_list("pk", flat=True)[0]  # type: ignore[index]
            except (Tenant.DoesNotExist, IndexError):
                host_sub = None

        # A session selector is valid only after membership validation below.
        session = getattr(request, "session", None)
        selected_tenant_id = (
            session.get(TENANT_SELECTOR_SESSION_KEY)
            if session is not None
            else None
        )
        if selected_tenant_id is not None:
            try:
                return int(selected_tenant_id)
            except (TypeError, ValueError):
                if session is not None:
                    session.pop(TENANT_SELECTOR_SESSION_KEY, None)

        return None

    # ---------------------------------------------------------------- membership layer
    def _resolve_active_membership(
        self, hint_tenant_id: int | None, user: User
    ) -> tuple[Tenant | None, TenantMembership | None | int]:
        """Query TenantMembership for *user* + *tenant_hint* and return (tenant, active_membership) only when valid.

        Returns ``(None, None)`` on any failure path (fail-closed).
        May return ``(<tenant>, count=409)`` when user has multiple active memberships
        and no explicit selector was provided → caller should emit a 409 response.
        """
        from apps.accounts.models import (  # type: ignore[assignment]
            TenantMemberStatus,
        )
        from apps.tenants.models import (  # type: ignore[assignment]
            Tenant as TenantModel,
        )
        from apps.tenants.models import TenantStatus

        # --- fast-path: hint is given -------------------------------------------
        if hint_tenant_id is not None:
            try:
                tenant = TenantModel.objects.get(pk=hint_tenant_id)
            except (TenantModel.DoesNotExist, ValueError):
                return None, None

            membership = (
                tenant.memberships.filter(user=user, status=TenantMemberStatus.ACTIVE)
                    .select_related("user")
                    .first()
            )
            if membership is not None and tenant.status == TenantStatus.ACTIVE:
                return tenant, membership  # type: ignore[misc]
            return None, None

        # --- slow-path: no hint → scan all active memberships of the user -------
        memberships_raw = list(
            user.tenant_memberships.filter(status=TenantMemberStatus.ACTIVE)
                .select_related("tenant")
                .order_by("tenant__name")
        )
        if not memberships_raw:
            return None, None

        # Multi-tenant without selector → fail-closed with 409.
        if len(memberships_raw) > 1:
            return None, 409  # type: ignore[return-value]

        member = memberships_raw[0]
        if member.tenant.status != TenantStatus.ACTIVE:
            return None, None
        return member.tenant, member  # type: ignore[misc]

    # ------------------------------------------------------------------ entrypoint
    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Resolve tenant context for every authenticated request."""
        clear_tenant_context()
        request.tenant = None       # type: ignore[attr-defined]
        request.membership = None   # type: ignore[attr-defined]
        request.role = None         # type: ignore[attr-defined]

        from django.contrib.auth import get_user_model

        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return self.get_response(request)

        User = get_user_model()

        try:
            fresh_user = User.objects.get(pk=user.pk)
        except User.DoesNotExist:
            return self.get_response(request)

        if not fresh_user.is_active:
            return self.get_response(request)

        hint_id = self._hint_tenant_from_request(request)
        result = self._resolve_active_membership(hint_id, fresh_user)  # type: ignore[arg-type]

        if isinstance(result[1], int):
            if request.path in TENANT_AMBIGUITY_BYPASS_PATHS or request.path.startswith(
                PUBLIC_TENANT_SCOPED_PREFIXES
            ):
                return self.get_response(request)
            return JsonResponse(
                {"error": "multiple_tenant_selection_required",
                 "message": "Select one tenant before using scoped APIs."},
                status=409,
            )

        tenant, membership = result
        if not tenant or not membership:
            return self.get_response(request)

        request.tenant = tenant              # type: ignore[attr-defined]
        request.membership = membership      # type: ignore[attr-defined]
        request.role = membership.role       # type: ignore[attr-defined]
        set_tenant_context(tenant, membership)

        try:
            return self.get_response(request)
        finally:
            clear_tenant_context()
