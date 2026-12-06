"""Public Customer magic-link auth views.

Provides:
- POST /api/customer/shops/{tenant_slug}/auth/magic-link/
- POST /api/customer/shops/{tenant_slug}/auth/magic-link/consume/
- GET  /api/customer/shops/{tenant_slug}/auth/session/

=== AUTHORITY RULES (TASK-CUSTOMER-AUTH-011-R1B) ===

These rules are the single authoritative source for how Customer Bearer and
Staff/Admin cookie session contexts interact.  They must remain true after any
future change.

1. **Customer Bearer is per-view only.**
   It is declared exclusively on ``SessionProbeView.authentication_classes``
   and nowhere else — not in DRF global defaults, not in middleware, not in
   any other view.

2. **Tenant resolution for Customer Bearer views:**
   - ``MagicLinkRequestView`` / ``MagicLinkConsumeView``: tenant is resolved
     from the URL path kwarg ``tenant_slug`` via ``get_object_or_404(Tenant)``.
     No ``request.user``, ``request.auth``, or ``request.tenant`` from any
     other source influences tenant resolution.
   - ``SessionProbeView``: tenant is resolved from the URL path kwarg AND
     verified against the session's identity tenant in
     ``CustomerBearerAuthentication.authenticate()`` (cross-tenant sessions
     are rejected).

3. **Mixed Staff/Admin cookie + Customer Bearer is rejected:**
    - TenantMiddleware may set Staff context before DRF authentication. A
      Customer Bearer view rejects any request whose underlying Django request
      already has an authenticated session user, before Customer token lookup.
    - This applies equally to same-tenant and cross-tenant combinations and
      returns the generic Customer authentication 401 contract.

4. **No privilege crossover:**
    - On an accepted Customer Bearer request, DRF sets
      ``request.user`` to ``CustomerIdentityPrincipal`` and ``request.auth``
      to ``CustomerSession``. They never acquire Staff/Admin roles or
      memberships.
   - Staff/Admin cookie requests carry a Django User on ``request.user`` and
     a ``TenantMembership`` on ``request.membership``.  They never become
     Customer Bearer principals.

5. **Cross-tenant handling:**
    - If a Staff cookie belongs to Tenant A and a Customer Bearer belongs to
      Tenant B, the request is rejected. A Customer Bearer without a Django
      session still requires its identity tenant to match the URL tenant slug.

6. **Malformed/invalid Customer Bearer + valid Staff cookie:**
   - Malformed Bearer → 401 on SessionProbeView (CustomerBearerAuthentication).
   - Valid Staff cookie on a different view (e.g. /api/auth/me/) → proceeds
     normally via SessionAuthentication.  No interference.

7. **TenantMiddleware scope:**
    - TenantMiddleware only sees the underlying Django session user because it
      runs before DRF. A Bearer-only request has no authenticated Django user,
      so URL-path tenant plus the Customer session identity are authoritative.
    - A mixed request is rejected rather than attempting to clear or rebind
      Staff tenant context.

"""

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.customers.authentication import CustomerBearerAuthentication
from apps.customers.customer_auth_serializers import (
    MagicLinkConsumeSerializer,
    MagicLinkRequestSerializer,
)
from apps.customers.identity import (
    IdentityError,
    _sha256_hex,
    accept_magic_link_request,
    consume_magic_link,
)
from apps.customers.models import CustomerSession
from apps.customers.throttles import (
    CustomerMagicLinkConsumeIPThrottle,
    CustomerMagicLinkConsumeTenantThrottle,
    CustomerMagicLinkEmailThrottle,
    CustomerMagicLinkRequestThrottle,
)
from apps.tenants.models import Tenant, TenantStatus


class MagicLinkRequestView(APIView):
    """Issue a one-time magic-link code for the given tenant."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [CustomerMagicLinkRequestThrottle, CustomerMagicLinkEmailThrottle]
    http_method_names = ["post"]

    def post(self, request: Request, tenant_slug: str) -> Response:
        # Resolve and validate tenant.
        tenant = get_object_or_404(
            Tenant,
            slug__iexact=tenant_slug,
            status=TenantStatus.ACTIVE,
        )
        # Set tenant on request for throttle lookup.
        request.tenant = tenant  # type: ignore[attr-defined]

        serializer = MagicLinkRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]

        accept_magic_link_request(email=email, tenant_id=tenant.pk)

        return Response(
            {"status": "accepted"},
            status=status.HTTP_202_ACCEPTED,
        )


class MagicLinkConsumeView(APIView):
    """Consume a magic-link code and return an opaque session token."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [
        CustomerMagicLinkConsumeIPThrottle,
        CustomerMagicLinkConsumeTenantThrottle,
    ]
    http_method_names = ["post"]

    def post(self, request: Request, tenant_slug: str) -> Response:
        tenant = get_object_or_404(
            Tenant,
            slug__iexact=tenant_slug,
            status=TenantStatus.ACTIVE,
        )
        request.tenant = tenant  # type: ignore[attr-defined]

        serializer = MagicLinkConsumeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        code = serializer.validated_data["code"]

        try:
            result = consume_magic_link(code=code, tenant_id=tenant.pk)
        except IdentityError:
            return Response(
                {"detail": "Invalid or expired verification code."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Look up the newly created session to get expires_at.
        session = (
            CustomerSession.objects.filter(
                identity_id=result.identity_id,
                token_hash=_sha256_hex(result.session_token_raw),
                revoked_at__isnull=True,
            )
            .order_by("-created_at")
            .first()
        )

        return Response(
            {
                "session_token": result.session_token_raw,  # Only returned here.
                "expires_at": session.expires_at if session else None,
                "authenticated": True,
            },
            status=status.HTTP_200_OK,
        )


class SessionProbeView(APIView):
    """Probe the authenticated Customer session.

    Uses dedicated CustomerBearerAuthentication (not global defaults).
    Returns non-PII session info only.
    """

    authentication_classes = [CustomerBearerAuthentication]
    permission_classes = [IsAuthenticated]
    http_method_names = ["get"]

    def get(self, request: Request, tenant_slug: str) -> Response:
        session = request.auth

        return Response(
            {
                "authenticated": True,
                "expires_at": session.expires_at.isoformat(),
            },
            status=status.HTTP_200_OK,
        )
