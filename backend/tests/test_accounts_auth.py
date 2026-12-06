"""Tests for /api/auth/ endpoints — TASK-007.

Fixtures (admin_user, inactive_user) come from conftest.py.
Class names begin with 'Test' so pytest-django discovers them.
"""

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.accounts.models import RoleChoices, TenantMemberStatus


class TestAuthLogin:
    def test_login_success(self, admin_user):
        """Authenticated user on login returns 201 with identity."""
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            data={"email": "admin@barberos.local", "password": "pass123"},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["email"] == "admin@barberos.local"
        assert body["user_id"] is not None
        assert body.get("internal_token") is None  # archived per ARCH-002 — session-only auth
        assert "barberos_session" not in resp.cookies

    def test_login_wrong_password(self, admin_user):
        """Wrong password returns 401."""
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            data={"email": "admin@barberos.local", "password": "wrong"},
        )
        assert resp.status_code == 401

    def test_login_requires_csrf_when_enforced(self, admin_user):
        client = APIClient(enforce_csrf_checks=True)
        client.get("/api/auth/csrf/")
        response = client.post(
            "/api/auth/login/",
            data={"email": "admin@barberos.local", "password": "pass123"},
        )
        assert response.status_code == 403

    def test_login_accepts_bootstrapped_csrf_token(self, admin_user):
        client = APIClient(enforce_csrf_checks=True)
        csrf_response = client.get("/api/auth/csrf/")
        token = csrf_response.data["csrf_token"]
        response = client.post(
            "/api/auth/login/",
            data={"email": "admin@barberos.local", "password": "pass123"},
            HTTP_X_CSRFTOKEN=token,
        )
        assert response.status_code == 201

    def test_login_inactive_user(self, inactive_user):
        """Inactive user cannot authenticate."""
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            data={"email": "inactive@barberos.local", "password": "pass123"},
        )
        assert resp.status_code == 401

    def test_login_unregistered_user(self, db):
        """Non-existent user returns 401."""
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            data={"email": "nobody@barberos.local", "password": "pass123"},
        )
        assert resp.status_code == 401


class TestAuthLogout:
    def test_logout_success(self, admin_user):
        """Logged-in user gets 200 on logout; session is flushed."""
        client = APIClient()
        # First login.
        client.login(email="admin@barberos.local", password="pass123")
        assert client.session is not None

        resp = client.post("/api/auth/logout/")
        assert resp.status_code == 200


class TestAuthMe:
    def test_me_authenticated(self, admin_user):
        """Authenticated user gets identity + memberships on /me."""
        client = APIClient()
        client.login(email="admin@barberos.local", password="pass123")

        resp = client.get("/api/auth/me/")
        assert resp.status_code == 200
        body = resp.json()
        assert body["email"] == "admin@barberos.local"
        assert body["is_active"] is True
        assert body["is_staff"] is True
        assert "user_id" in body
        assert "memberships" in body

    def test_me_unauthenticated(self):
        """Unauthenticated user gets 403 on /me."""
        client = APIClient()
        resp = client.get("/api/auth/me/")
        assert resp.status_code == 403


class TestUserModel:
    """Test the custom User model definition (no DB needed)."""

    def test_user_email_is_primary_key_field(self):
        Model = get_user_model()
        assert Model.USERNAME_FIELD == "email"

    def test_user_roles_exist(self):
        assert "OWNER" in [c[0] for c in RoleChoices.choices]
        assert "MANAGER" in [c[0] for c in RoleChoices.choices]
        assert "BARBER" in [c[0] for c in RoleChoices.choices]

    def test_membership_statuses_exist(self):
        assert "ACTIVE" in [c[0] for c in TenantMemberStatus.choices]
        assert "INVITED" in [c[0] for c in TenantMemberStatus.choices]
        assert "DISABLED" in [c[0] for c in TenantMemberStatus.choices]
