"""Customer opaque Bearer DRF authentication class.

Validates a Customer session token by hashing the presented bearer value and
looking up an active, unexpired ``CustomerSession`` row whose identity tenant
matches the route-level ``tenant_slug`` context.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from apps.customers.models import CustomerSession
from apps.tenants.models import TenantStatus

_AUTH_FAILURE_MESSAGE = "Authentication credentials were not provided or are invalid."


@dataclass(frozen=True)
class CustomerIdentityPrincipal:
    """Minimal DRF principal for a verified Customer identity, never a User."""

    customer_identity: object

    @property
    def is_authenticated(self) -> bool:
        return True


def _sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class CustomerBearerAuthentication(BaseAuthentication):
    """Opaque Bearer authentication for Customer sessions.

    * Accepts ``Authorization: Bearer <opaque-session>`` only.
    * Resolves ``tenant_slug`` from URL kwargs.
    * Requires active, unexpired session with verified identity and no revocation.
    * Returns generic 401 for any failure mode.
    """

    keyword = "Bearer"

    def authenticate(self, request):
        auth = self._extract_auth(request)
        if auth is None:
            return None  # type: ignore[return-value]

        # A Customer Bearer request must never share authority with an existing
        # Django session. TenantMiddleware has already processed the underlying
        # HttpRequest at this point, so rejecting the mixed credentials prevents
        # a Staff/Admin tenant context from surviving into a Customer view.
        django_request = getattr(request, "_request", request)
        django_user = getattr(django_request, "user", None)
        if django_user and getattr(django_user, "is_authenticated", False):
            raise AuthenticationFailed(_AUTH_FAILURE_MESSAGE)

        bearer_token, tenant_slug = auth

        try:
            session = (
                CustomerSession.objects.select_related("identity", "identity__tenant")
                .filter(
                    token_hash=_sha256_hex(bearer_token),
                    revoked_at__isnull=True,
                    expires_at__gt=self._now(),
                    identity__verified_at__isnull=False,
                    identity__tenant__slug__iexact=tenant_slug,
                    identity__tenant__status=TenantStatus.ACTIVE,
                )
                .get()
            )
        except CustomerSession.DoesNotExist:
            raise AuthenticationFailed(_AUTH_FAILURE_MESSAGE)

        return (CustomerIdentityPrincipal(session.identity), session)

    def _extract_auth(self, request):
        header = get_authorization_header(request).split()
        if not header:
            return None
        if len(header) != 2 or header[0].lower() != b"bearer":
            raise AuthenticationFailed(_AUTH_FAILURE_MESSAGE)
        try:
            token_part = header[1].decode("ascii")
        except UnicodeDecodeError:
            raise AuthenticationFailed(_AUTH_FAILURE_MESSAGE)

        # Extract tenant_slug from URL path: /api/customer/shops/<slug>/auth/...
        # This is more reliable than resolver_match in test clients.
        tenant_slug = None
        # Try resolver_match kwargs first (standard DRF behavior).
        tenant_slug = getattr(
            getattr(request, "resolver_match", None), "kwargs", {}
        ).get("tenant_slug")

        # Fallback: parse from URL path.
        if not tenant_slug:
            path_parts = request.path.strip("/").split("/")
            # Expected: ["api", "customer", "shops", "<slug>", "auth", ...]
            try:
                idx = path_parts.index("shops")
                if idx + 1 < len(path_parts):
                    tenant_slug = path_parts[idx + 1]
            except (ValueError, IndexError):
                pass

        if not tenant_slug:
            raise AuthenticationFailed(_AUTH_FAILURE_MESSAGE)
        return (token_part, tenant_slug)

    def authenticate_header(self, request) -> str:
        return self.keyword

    def _now(self):
        from django.utils import timezone

        return timezone.now()
