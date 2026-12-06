"""Authentication views for BarberOS.

Minimal first-party auth using Django's session authentication + HttpOnly cookies.
No third-party auth or JWT by default.

Endpoints:
    - POST /api/auth/login/   — authenticate, set session cookie (HttpOnly)
    - POST /api/auth/logout/  — flush session
    - GET  /api/auth/me/      — return authenticated user identity + memberships
"""

from __future__ import annotations

from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from rest_framework import status, views
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from .serializers import LoginSerializer


@method_decorator(csrf_protect, name="dispatch")
class AuthLoginView(views.APIView):
    """Authenticate user with email + password and start a session."""

    permission_classes = [AllowAny]  # noqa: SIM106 — intentionally public endpoint.
    serializer_class = LoginSerializer

    def post(self, request: Request):
        serializer = self.serializer_class(data=request.data, context={"request": request})

        if not serializer.is_valid():
            errors = serializer.errors
            if isinstance(errors, dict) and ("email" in errors or "non_field_errors" in errors):
                return Response(errors, status=status.HTTP_401_UNAUTHORIZED)
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        user = serializer.validated_data["user"]  # type: ignore[typeddict-item]

        try:
            from django.contrib.auth import login as _django_login
        except ImportError:
            _django_login = None

        if _django_login is not None:
            _django_login(request, user)  # type: ignore[arg-type]

        response = Response({
            "message": "Login successful.",
            "user_id": str(user.pk),
            "email": user.email,
        }, status=status.HTTP_201_CREATED)

        return response


@method_decorator(csrf_protect, name="dispatch")
class AuthLogoutView(views.APIView):
    """Destroy the current session."""

    permission_classes = [AllowAny]

    def post(self, request: Request):
        try:
            from django.contrib.auth import logout as _django_logout
            _django_logout(request)  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001, S110
            pass

        response = Response(
            {"message": "Logout successful."},
            status=status.HTTP_200_OK,
        )
        return response


class AuthCsrfView(views.APIView):
    """Issue the CSRF cookie/token pair needed by browser clients."""

    permission_classes = [AllowAny]

    def get(self, request: Request):
        return Response({"csrf_token": get_token(request)}, status=status.HTTP_200_OK)


class AuthMeView(views.APIView):
    """Return the authenticated user's identity and memberships."""

    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request: Request):
        user = request.user
        memberships_data = []

        if hasattr(user, "tenant_memberships"):
            for m in user.tenant_memberships.all():
                memberships_data.append({
                    "tenant_id": str(m.tenant.pk),
                    "tenant_name": m.tenant.name,
                    "role": m.role,
                    "status": m.status,
                })

        return Response({
            "user_id": str(user.pk),
            "email": user.email,
            "phone": user.phone,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "is_active": user.is_active,
            "is_staff": user.is_staff,
            "memberships": memberships_data,
        })
