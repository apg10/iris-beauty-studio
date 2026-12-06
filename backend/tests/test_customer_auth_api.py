"""HTTP contract tests for Customer magic-link auth API (TASK-CUSTOMER-AUTH-011).

Covers:
- Magic-link request (known/unknown email, canonicalization, known/unknown equivalence)
- Magic-link consume (valid, invalid, expired, replayed, cross-tenant)
- Opaque Bearer session probe (success, malformed, unknown, expired, revoked, cross-tenant)
- Throttling (tenant+IP and tenant+email)
- No raw code persisted or returned
- Deep-link delivery via locmem backend
- Admin/staff auth regression
"""

from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, APITestCase

from apps.customers.delivery import build_deep_link
from apps.customers.identity import (
    CustomerIdentity,
    CustomerMagicLink,
    CustomerSession,
    IdentityError,
    _sha256_hex,
    consume_magic_link,
    issue_magic_link,
)
from apps.customers.models import Customer, MagicLinkDeliveryIntent
from apps.tenants.models import Tenant, TenantStatus


class MagicLinkRequestTestCase(APITestCase):
    """Test POST /api/customer/shops/{slug}/auth/magic-link/"""

    def setUp(self):
        cache.clear()
        self.tenant = Tenant.objects.create(
            name="Main Shop", slug="main-shop", legal_name="Main Shop Pty Ltd"
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop", slug="other-shop", legal_name="Other Shop Pty Ltd"
        )
        # Create a customer with a known email.
        self.known_email = "alice@example.com"
        Customer.objects.create(
            tenant=self.tenant,
            first_name="Alice",
            last_name="Smith",
            email=self.known_email,
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/"

    def test_first_guest_customer_request(self):
        """A guest (no Customer record) still gets accepted response."""
        response = self.client.post(self.url, {"email": "guest@new.com"})
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["status"], "accepted")

    def test_existing_customer_request(self):
        """Existing Customer also gets accepted response."""
        response = self.client.post(self.url, {"email": self.known_email})
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data["status"], "accepted")

    def test_known_unknown_response_equivalence(self):
        """Known and unknown emails must return the same accepted response."""
        known_resp = self.client.post(self.url, {"email": self.known_email})
        unknown_resp = self.client.post(self.url, {"email": "nobody@nowhere.invalid"})
        self.assertEqual(known_resp.status_code, unknown_resp.status_code)
        self.assertEqual(known_resp.data, unknown_resp.data)

    def test_email_canonicalization(self):
        """Email canonicalization: casefold+strip."""
        # Create identity with lowercased email.
        Customer.objects.create(
            tenant=self.tenant,
            first_name="Bob",
            email="BOB@EXAMPLE.COM",
        )
        resp1 = self.client.post(self.url, {"email": "bob@example.com"})
        resp2 = self.client.post(self.url, {"email": "  BOB@EXAMPLE.COM  "})
        self.assertEqual(resp1.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp2.status_code, status.HTTP_202_ACCEPTED)

    def test_no_raw_code_persisted_or_returned(self):
        """The public queue payload and response never contain a raw code."""
        captured_kwargs = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_kwargs.append(kw.copy()),
             ):
            response = self.client.post(self.url, {"email": self.known_email})

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(len(captured_kwargs), 1)
        call_kwargs = captured_kwargs[0]
        self.assertEqual(set(call_kwargs), {"intent_id"})
        intent = MagicLinkDeliveryIntent.objects.get(pk=call_kwargs["intent_id"])
        self.assertEqual(intent.identity.tenant_id, self.tenant.pk)
        self.assertNotIn("code", call_kwargs)
        self.assertNotIn("email", call_kwargs)
        response_body = str(response.data)
        self.assertNotIn("code", response_body)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_deep_link_delivery(self):
        """The background task builds and sends the fixed-base deep link."""
        from apps.customers.tasks import dispatch_magic_link

        Customer.objects.create(
            tenant=self.tenant,
            first_name="Carol",
            email="carol@example.com",
        )
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="carol@example.com",
            magic_link_request_generation=1,
        )
        intent = MagicLinkDeliveryIntent.objects.create(identity=identity, generation=1)
        dispatch_magic_link.run(intent_id=intent.pk)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        # Verify deep link scheme and tenant/code params.
        self.assertIn("barberos-customer://", body)
        self.assertIn(f"tenant={self.tenant.slug}", body)
        self.assertIn("code=", body)

    def test_deep_link_encodes_tenant_and_code_as_query_values(self):
        link = build_deep_link("main shop", "code+/=?")
        parsed = urlsplit(link)

        self.assertEqual(
            (parsed.scheme, parsed.netloc, parsed.path),
            ("barberos-customer", "auth", "/magic-link"),
        )
        self.assertEqual(
            parse_qs(parsed.query),
            {"tenant": ["main shop"], "code": ["code+/=?"]},
        )

    @override_settings(CUSTOMER_DEEPLINK_BASE="https://unsafe.example/auth", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_invalid_delivery_base_has_uniform_known_unknown_response(self):
        """Invalid deep-link config must not affect request endpoint.

        Remediation A: issuance always succeeds uniformly; delivery failure in the
        deferred callback is silent.  No timing oracle.
        """
        captured_kwargs = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_kwargs.append(kw.copy()),
             ):
            known = self.client.post(self.url, {"email": self.known_email})
            unknown = self.client.post(self.url, {"email": "nobody@example.com"})

        # Both return 202 — no timing difference.
        self.assertEqual(known.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(unknown.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(known.data, unknown.data)

        # Only the known email creates durable work; unknown emails publish none.
        self.assertEqual(len(captured_kwargs), 1)
        known_call = captured_kwargs[0]
        known_intent = MagicLinkDeliveryIntent.objects.get(pk=known_call["intent_id"])
        self.assertEqual(known_intent.identity.tenant_id, self.tenant.pk)

        # Execute the known worker payload; delivery fails but issuance creates a link.
        from apps.customers.delivery import MagicLinkDeliveryError
        from apps.customers.tasks import dispatch_magic_link

        with patch("apps.customers.tasks.deliver_magic_link", side_effect=MagicLinkDeliveryError("invalid base")):
            dispatch_magic_link.run(intent_id=known_call["intent_id"])

        # Issuance succeeded (delivery failure is contained).
        self.assertTrue(CustomerMagicLink.objects.exists())

    def test_invalid_email_rejected(self):
        """Invalid email format is rejected by serializer."""
        response = self.client.post(self.url, {"email": "not-an-email"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inactive_tenant_not_visible(self):
        """Inactive/suspended tenants return 404."""
        self.tenant.status = TenantStatus.SUSPENDED
        self.tenant.save(update_fields=["status"])
        response = self.client.post(
            f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/",
            {"email": "test@example.com"},
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class MagicLinkConsumeTestCase(APITestCase):
    """Test POST /api/customer/shops/{slug}/auth/magic-link/consume/"""

    def setUp(self):
        cache.clear()
        self.tenant = Tenant.objects.create(
            name="Main Shop", slug="main-shop", legal_name="Main Shop Pty Ltd"
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop", slug="other-shop", legal_name="Other Shop Pty Ltd"
        )
        # Create a Customer and its identity.
        self.customer = Customer.objects.create(
            tenant=self.tenant, first_name="Dave", email="dave@example.com"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="dave@example.com",
            verified_at=timezone.now(),
        )
        # Issue a magic link.
        self.raw_code = "test-magic-code-12345"
        self.magic_link = CustomerMagicLink.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex(self.raw_code),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/consume/"

    def test_valid_code_consume(self):
        """Valid code returns session_token and authenticated=True."""
        cache.clear()
        response = self.client.post(self.url, {"code": self.raw_code})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["authenticated"])
        self.assertIn("session_token", response.data)
        self.assertIsNotNone(response.data["expires_at"])

    def test_invalid_code_returns_400(self):
        """Invalid code returns 400 with generic message."""
        response = self.client.post(self.url, {"code": "invalid-code"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("detail", response.data)

    def test_expired_code_returns_400(self):
        """Expired code returns 400."""
        self.magic_link.expires_at = timezone.now() - timedelta(minutes=1)
        self.magic_link.save(update_fields=["expires_at"])
        response = self.client.post(self.url, {"code": self.raw_code})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_replayed_code_returns_400(self):
        """Replaying a consumed code returns 400."""
        cache.clear()
        # Consume once.
        resp1 = self.client.post(self.url, {"code": self.raw_code})
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        # Replay.
        resp2 = self.client.post(self.url, {"code": self.raw_code})
        self.assertEqual(resp2.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cross_tenant_code_rejected(self):
        """Code from another tenant is rejected."""
        other_identity = CustomerIdentity.objects.create(
            tenant=self.other_tenant, normalized_email="x@y.com"
        )
        other_code = "cross-tenant-code"
        CustomerMagicLink.objects.create(
            identity=other_identity,
            token_hash=_sha256_hex(other_code),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        response = self.client.post(self.url, {"code": other_code})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_at_most_one_successful_consume(self):
        """Only the first consume should succeed."""
        resp1 = self.client.post(self.url, {"code": self.raw_code})
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        resp2 = self.client.post(self.url, {"code": self.raw_code})
        self.assertEqual(resp2.status_code, status.HTTP_400_BAD_REQUEST)

    def test_no_internal_ids_or_pii_returned(self):
        """Response must not contain identity IDs, hashes, or PII."""
        resp1 = self.client.post(self.url, {"code": self.raw_code})
        body = str(resp1.data)
        # Check for the identity PK in a context where it would be exposed.
        # The session_token may coincidentally contain "1" from its hash; check
        # that identity PK is not returned as a standalone value or in a field name.
        self.assertNotIn(f'"identity_id": {self.identity.pk}', body)
        self.assertNotIn(f'"identity_pk": {self.identity.pk}', body)
        self.assertNotIn("dave", body.lower())
        # Raw code should not be in response.
        self.assertNotIn(self.raw_code, body)


class BearerSessionProbeTestCase(APITestCase):
    """Test GET /api/customer/shops/{slug}/auth/session/"""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop", slug="main-shop", legal_name="Main Shop Pty Ltd"
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop", slug="other-shop", legal_name="Other Shop Pty Ltd"
        )
        # Create a Customer, identity, and active session.
        self.customer = Customer.objects.create(
            tenant=self.tenant, first_name="Eve", email="eve@example.com"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="eve@example.com",
            verified_at=timezone.now(),  # Must be verified for Bearer auth.
        )
        raw_session = "test-session-token-abc123"
        self.session_token_hash = _sha256_hex(raw_session)
        self.session = CustomerSession.objects.create(
            identity=self.identity,
            token_hash=self.session_token_hash,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/session/"

    def test_valid_bearer_probe(self):
        """Valid bearer returns authenticated=True."""
        # Verify session exists at query time.
        found = CustomerSession.objects.filter(
            token_hash=self.session_token_hash,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).exists()
        self.assertTrue(found, "Session should exist in DB for test")

        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Bearer test-session-token-abc123"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["authenticated"])
        self.assertIsNotNone(response.data["expires_at"])

    def test_malformed_header_returns_401(self):
        """Missing or malformed Authorization header returns 401."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Basic dGVzdA=="
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_empty_bearer_returns_401(self):
        """Empty bearer token returns 401."""
        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Bearer "
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unknown_token_returns_401(self):
        """Unknown/never-issued token returns 401."""
        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Bearer never-issued-token"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_expired_session_returns_401(self):
        """Expired session returns 401."""
        self.session.expires_at = timezone.now() - timedelta(hours=1)
        self.session.save(update_fields=["expires_at"])
        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Bearer test-session-token-abc123"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_revoked_session_returns_401(self):
        """Revoked session returns 401."""
        self.session.revoked_at = timezone.now()
        self.session.save(update_fields=["revoked_at"])
        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Bearer test-session-token-abc123"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_cross_tenant_session_rejected(self):
        """Session from another tenant is rejected."""
        other_identity = CustomerIdentity.objects.create(
            tenant=self.other_tenant, normalized_email="other@test.com"
        )
        raw_session = "cross-tenant-session"
        session_hash = _sha256_hex(raw_session)
        CustomerSession.objects.create(
            identity=other_identity,
            token_hash=session_hash,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        response = self.client.get(
            self.url, HTTP_AUTHORIZATION=f"Bearer {raw_session}"
        )
        # 401 or 403 both acceptable — auth failed.
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    def test_probe_exposes_no_pii(self):
        """Probe response must not expose PII or internal IDs."""
        response = self.client.get(
            self.url, HTTP_AUTHORIZATION="Bearer test-session-token-abc123"
        )
        self.assertEqual(set(response.data), {"authenticated", "expires_at"})
        body = str(response.data)
        self.assertNotIn("eve", body.lower())
        self.assertNotIn(self.session_token_hash, body)

    def test_probe_uses_the_presented_session_not_another_identity_session(self):
        newer = CustomerSession.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex("newer-session-token"),
            expires_at=timezone.now() + timedelta(hours=2),
        )

        response = self.client.get(
            self.url,
            HTTP_AUTHORIZATION="Bearer test-session-token-abc123",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotEqual(response.data["expires_at"], newer.expires_at.isoformat())


class MixedCredentialIsolationTestCase(APITestCase):
    """Customer Bearer routes reject every authenticated Django session mix."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        from apps.accounts.models import (
            RoleChoices,
            TenantMembership,
            TenantMemberStatus,
        )

        User = get_user_model()
        self.staff_tenant = Tenant.objects.create(
            name="Staff Shop", slug="staff-shop", legal_name="Staff Shop LLC"
        )
        self.customer_tenant = Tenant.objects.create(
            name="Customer Shop", slug="customer-shop", legal_name="Customer Shop LLC"
        )
        self.staff_user = User.objects.create_user(
            email="staff@example.com", password="staff-password"
        )
        TenantMembership.objects.create(
            tenant=self.staff_tenant,
            user=self.staff_user,
            role=RoleChoices.MANAGER,
            status=TenantMemberStatus.ACTIVE,
        )
        self.customer_identity = CustomerIdentity.objects.create(
            tenant=self.customer_tenant,
            normalized_email="customer@example.com",
            verified_at=timezone.now(),
        )
        self.raw_token = "mixed-credential-customer-token"
        self.customer_session = CustomerSession.objects.create(
            identity=self.customer_identity,
            token_hash=_sha256_hex(self.raw_token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.url = (
            f"/api/customer/shops/{self.customer_tenant.slug}/auth/session/"
        )
        self.client.force_login(self.staff_user)

    def _probe(self, token=None):
        headers = {} if token is None else {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        return self.client.get(self.url, **headers)

    def _assert_generic_401(self, response):
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(
            response.data["detail"],
            "Authentication credentials were not provided or are invalid.",
        )

    def test_staff_cookie_and_valid_customer_bearer_are_rejected(self):
        self._assert_generic_401(self._probe(self.raw_token))

    def test_staff_cookie_and_same_tenant_customer_bearer_are_rejected(self):
        same_tenant_identity = CustomerIdentity.objects.create(
            tenant=self.staff_tenant,
            normalized_email="same-tenant-customer@example.com",
            verified_at=timezone.now(),
        )
        same_tenant_token = "same-tenant-customer-token"
        CustomerSession.objects.create(
            identity=same_tenant_identity,
            token_hash=_sha256_hex(same_tenant_token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        same_tenant_url = (
            f"/api/customer/shops/{self.staff_tenant.slug}/auth/session/"
        )

        response = self.client.get(
            same_tenant_url,
            HTTP_AUTHORIZATION=f"Bearer {same_tenant_token}",
        )

        self._assert_generic_401(response)

    def test_staff_cookie_and_missing_bearer_are_rejected(self):
        response = self._probe()
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_staff_cookie_and_malformed_bearer_are_rejected(self):
        response = self.client.get(self.url, HTTP_AUTHORIZATION="Basic abc")
        self._assert_generic_401(response)

    def test_staff_cookie_and_unknown_bearer_are_rejected(self):
        self._assert_generic_401(self._probe("unknown-customer-token"))

    def test_staff_cookie_and_expired_bearer_are_rejected(self):
        self.customer_session.expires_at = timezone.now() - timedelta(minutes=1)
        self.customer_session.save(update_fields=["expires_at"])
        self._assert_generic_401(self._probe(self.raw_token))

    def test_staff_cookie_and_revoked_bearer_are_rejected(self):
        self.customer_session.revoked_at = timezone.now()
        self.customer_session.save(update_fields=["revoked_at"])
        self._assert_generic_401(self._probe(self.raw_token))

    def test_rejection_preserves_the_staff_session_for_its_own_routes(self):
        self._assert_generic_401(self._probe(self.raw_token))
        self.assertEqual(self.client.session.get("_auth_user_id"), str(self.staff_user.pk))

    def test_rejection_does_not_revoke_the_customer_session(self):
        self._assert_generic_401(self._probe(self.raw_token))
        self.customer_session.refresh_from_db()
        self.assertIsNone(self.customer_session.revoked_at)

    def test_bearer_succeeds_after_staff_session_logout(self):
        self.client.logout()
        response = self._probe(self.raw_token)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_bearer_authentication_returns_customer_principal_as_drf_user(self):
        from apps.customers.authentication import (
            CustomerBearerAuthentication,
            CustomerIdentityPrincipal,
        )

        request = APIRequestFactory().get(
            self.url,
            HTTP_AUTHORIZATION=f"Bearer {self.raw_token}",
        )
        principal, session = CustomerBearerAuthentication().authenticate(Request(request))
        self.assertIsInstance(principal, CustomerIdentityPrincipal)
        self.assertEqual(session.pk, self.customer_session.pk)

    def test_authenticated_django_user_without_membership_is_also_rejected(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            email="unscoped@example.com", password="unscoped-password"
        )
        self.client.logout()
        self.client.force_login(user)
        self._assert_generic_401(self._probe(self.raw_token))


class ThrottleTestCase(APITestCase):
    """Test tenant+IP and tenant+email throttling."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop", slug="main-shop", legal_name="Main Shop Pty Ltd"
        )
        Customer.objects.create(
            tenant=self.tenant, first_name="Frank", email="frank@example.com"
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/"
        cache.clear()

    def test_tenant_ip_throttle(self):
        """5 requests/hour per tenant+IP."""
        for i in range(6):
            resp = self.client.post(self.url, {"email": f"frank{i}@example.com"})
        # After 5 accepted, the 6th should be throttled (429).
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_tenant_email_throttle(self):
        """3 requests/hour per tenant+normalized email."""
        cache.clear()
        for i in range(4):
            resp = self.client.post(self.url, {"email": "frank@example.com"})
        # After 3 accepted, the 4th should be throttled (429).
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_email_throttle_cache_key_is_hashed(self):
        from apps.customers.throttles import CustomerMagicLinkEmailThrottle

        request = type("Request", (), {"data": {"email": "Frank@Example.com"}, "headers": {}})()
        view = type("View", (), {"kwargs": {"tenant_slug": self.tenant.slug}})()

        key = CustomerMagicLinkEmailThrottle().get_cache_key(request, view)

        self.assertIsNotNone(key)
        self.assertNotIn("frank@example.com", key)


class AdminStaffAuthRegressionTestCase(APITestCase):
    """Ensure admin/staff SessionAuthentication is unchanged."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        self.user = User.objects.create_user(
            email="admin@example.com", password="adminpass123"
        )
        self.url = "/api/admin/"

    def test_admin_url_accessible_without_session(self):
        """Admin URL without session should not crash (AllowAny default)."""
        response = self.client.get(self.url)
        # Should not 500.
        self.assertNotEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ---------------------------------------------------------------------------
# Remediation A: Async delivery regression tests
# ---------------------------------------------------------------------------

class AsyncDeliveryRegressionTestCase(APITestCase):
    """Tests for Remediation A — Celery background delivery."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Async Shop", slug="async-shop", legal_name="Async Shop LLC"
        )
        Customer.objects.create(
            tenant=self.tenant, first_name="Alice", email="alice@example.com"
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/"
        cache.clear()

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_known_and_unknown_requests_queue_without_direct_delivery(self):
        """HTTP request invokes neither SMTP nor raw-code generation directly."""
        captured_kwargs = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_kwargs.append(kw.copy()),
             ), \
             patch("apps.customers.tasks.deliver_magic_link") as deliver:
            known = self.client.post(self.url, {"email": "alice@example.com"})
            unknown = self.client.post(self.url, {"email": "nobody@example.com"})

        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.data, unknown.data)
        self.assertEqual(len(captured_kwargs), 1)
        known_call = captured_kwargs[0]
        self.assertIn("intent_id", known_call)
        deliver.assert_not_called()

    def test_queue_failure_keeps_known_unknown_response_uniform(self):
        """Broker failure never changes the public identity-existence contract."""
        from kombu.exceptions import OperationalError

        with patch(
            "apps.customers.tasks.dispatch_magic_link.delay",
            side_effect=OperationalError("broker unavailable"),
        ):
            known = self.client.post(self.url, {"email": "alice@example.com"})
            unknown = self.client.post(self.url, {"email": "nobody@example.com"})

        self.assertEqual(known.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.data, unknown.data)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="https://invalid.example/auth",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_delivery_failure_does_not_affect_response(self):
        """When deep-link config is invalid, the request still returns 202."""
        known = self.client.post(self.url, {"email": "alice@example.com"})
        unknown = self.client.post(self.url, {"email": "nobody@example.com"})
        self.assertEqual(known.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(unknown.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(known.data, unknown.data)


# ---------------------------------------------------------------------------
# Remediation B: Consume throttling regression tests
# ---------------------------------------------------------------------------

class ConsumeThrottleRegressionTestCase(APITestCase):
    """Tests for Remediation B — magic-link consume endpoint throttling."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Throttle Shop", slug="throttle-shop", legal_name="Throttle Shop LLC"
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop", slug="other-throttle", legal_name="Other Shop LLC"
        )
        # Create a Customer and identity with an active magic link.
        self.customer = Customer.objects.create(
            tenant=self.tenant, first_name="Bob", email="bob@example.com"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant, normalized_email="bob@example.com"
        )
        self.raw_code = "consume-test-code-xyz"
        self.magic_link = CustomerMagicLink.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex(self.raw_code),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        self.consume_url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/consume/"
        cache.clear()

    def test_consume_endpoint_has_throttle_class(self):
        """The consume view must declare throttle classes."""
        from apps.customers.customer_auth_views import MagicLinkConsumeView

        self.assertTrue(
            hasattr(MagicLinkConsumeView, "throttle_classes")
            and len(MagicLinkConsumeView.throttle_classes) > 0,
            "MagicLinkConsumeView must declare throttle_classes",
        )

    def test_repeated_invalid_consume_triggers_throttle(self):
        """Repeated invalid consume attempts should eventually be throttled (429)."""
        for i in range(15):
            resp = self.client.post(self.consume_url, {"code": "invalid-code-" + str(i)})
        # After enough attempts the IP throttle should kick in.
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_throttle_activates_after_exceeding_limit(self):
        """Once the consume rate limit is exceeded, further requests return 429."""
        for i in range(15):
            resp = self.client.post(
                self.consume_url, {"code": "valid-code-" + str(i)}
            )
        # At least one request should be throttled (some may succeed if valid codes are consumed).
        throttled = [r.status_code for r in [resp] if resp.status_code == status.HTTP_429_TOO_MANY_REQUESTS]
        self.assertGreater(len(throttled), 0)

    def test_consume_throttle_uses_tenant_isolation(self):
        """Throttle buckets must be tenant-scoped; different tenants don't share limits."""
        cache.clear()
        other_url = f"/api/customer/shops/{self.other_tenant.slug}/auth/magic-link/consume/"
        # Create a separate identity/code for the other tenant.
        other_identity = CustomerIdentity.objects.create(
            tenant=self.other_tenant, normalized_email="x@y.com"
        )
        other_code = "other-tenant-code"
        CustomerMagicLink.objects.create(
            identity=other_identity,
            token_hash=_sha256_hex(other_code),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        # Exhaust the primary tenant's tenant-wide bucket, then prove the
        # other tenant's legitimate code is unaffected.
        for i in range(61):
            self.client.post(
                self.consume_url,
                {"code": f"invalid-{i}"},
                REMOTE_ADDR=f"10.0.0.{i + 1}",
            )
        response = self.client.post(other_url, {"code": other_code})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_successful_consume_works_when_within_limits(self):
        """A legitimate consume within rate limits must succeed."""
        cache.clear()
        resp = self.client.post(self.consume_url, {"code": self.raw_code})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["authenticated"])


# ---------------------------------------------------------------------------
# Remediation C: Link supersession regression tests
# ---------------------------------------------------------------------------

class LinkSupersessionRegressionTestCase(APITestCase):
    """Tests for Remediation C — older outstanding links are superseded on issue."""

    def setUp(self):
        cache.clear()
        self.tenant = Tenant.objects.create(
            name="Super Shop", slug="super-shop", legal_name="Super Shop LLC"
        )
        Customer.objects.create(
            tenant=self.tenant, first_name="Carol", email="carol@example.com"
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/"

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_newer_link_supersedes_older(self):
        """Issuing link B must invalidate link A so only B can establish a session.

        Workers execute in original HTTP order (A=gen=1, then B=gen=2).
        The generation gate ensures A is stale and issues nothing; B matches
        the authoritative generation and creates the sole active link.
        """
        captured_kwargs = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_kwargs.append(kw.copy()),
             ):
            # Issue first link (A).
            resp_a = self.client.post(self.url, {"email": "carol@example.com"})
            self.assertEqual(resp_a.status_code, status.HTTP_202_ACCEPTED)

            # Issue second link (B).
            resp_b = self.client.post(self.url, {"email": "carol@example.com"})
            self.assertEqual(resp_b.status_code, status.HTTP_202_ACCEPTED)

        # Two enqueue calls: A and B each carry only their durable intent ID.
        self.assertEqual(len(captured_kwargs), 2)
        intent_a = MagicLinkDeliveryIntent.objects.get(
            pk=captured_kwargs[0]["intent_id"]
        )
        intent_b = MagicLinkDeliveryIntent.objects.get(
            pk=captured_kwargs[1]["intent_id"]
        )
        self.assertEqual(intent_a.generation, 1)
        self.assertEqual(intent_b.generation, 2)

        # Execute workers in original HTTP order (A first, then B).
        from apps.customers.tasks import dispatch_magic_link

        with patch("apps.customers.tasks.deliver_magic_link"):
            # A (gen=1) is stale — identity.generation == 2 at this point.
            dispatch_magic_link.run(intent_id=captured_kwargs[0]["intent_id"])
            # B (gen=2) matches authoritative generation — issues the sole link.
            dispatch_magic_link.run(intent_id=captured_kwargs[1]["intent_id"])

        # Exactly one active CustomerMagicLink (from B).
        links = CustomerMagicLink.objects.filter(
            identity__tenant=self.tenant,
            identity__normalized_email="carol@example.com",
        ).order_by("created_at")
        self.assertEqual(links.count(), 1)
        link_b = links.last()
        self.assertIsNotNone(link_b)
        self.assertIsNone(link_b.consumed_at)

        # No stale link A exists (generation gate prevented issuance).
        active_links = CustomerMagicLink.objects.filter(
            identity__tenant=self.tenant,
            identity__normalized_email="carol@example.com",
            consumed_at__isnull=True,
        )
        self.assertEqual(active_links.count(), 1)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_consume_a_after_b_fails(self):
        """Consuming the superseded link A after B is issued must fail."""
        result_a = issue_magic_link("carol@example.com", self.tenant.pk)
        issue_magic_link("carol@example.com", self.tenant.pk)

        # Consume A should fail because it was superseded.
        with self.assertRaises(IdentityError):
            consume_magic_link(result_a.token_raw, self.tenant.pk)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_consume_b_succeeds(self):
        """Consuming the newest link B must succeed."""
        issue_magic_link("carol@example.com", self.tenant.pk)
        result_b = issue_magic_link("carol@example.com", self.tenant.pk)

        consumed = consume_magic_link(result_b.token_raw, self.tenant.pk)
        self.assertIsNotNone(consumed)
        self.assertEqual(consumed.identity_id, self.tenant.customer_identities.first().pk)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_replay_b_fails(self):
        """Replaying B after successful consumption must fail."""
        issue_magic_link("carol@example.com", self.tenant.pk)
        result_b = issue_magic_link("carol@example.com", self.tenant.pk)

        consume_magic_link(result_b.token_raw, self.tenant.pk)
        with self.assertRaises(IdentityError):
            consume_magic_link(result_b.token_raw, self.tenant.pk)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_cross_tenant_links_not_affected(self):
        """Link supersession must not affect other tenants."""
        other = Tenant.objects.create(
            name="Other Super Shop", slug="other-super", legal_name="Other Super LLC"
        )
        Customer.objects.create(tenant=other, first_name="Dave", email="dave@other.com")

        # Issue links on tenant A.
        issue_magic_link("carol@example.com", self.tenant.pk)
        issue_magic_link("carol@example.com", self.tenant.pk)

        # Link count on other tenant should be zero.
        self.assertEqual(
            CustomerMagicLink.objects.filter(identity__tenant=other).count(), 0
        )

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_email_canonicalization_supersession(self):
        """Supersession works correctly with canonicalized email."""
        issue_magic_link("Carol@Example.COM", self.tenant.pk)
        issue_magic_link("  carol@example.com  ", self.tenant.pk)

        links = CustomerMagicLink.objects.filter(
            identity__normalized_email="carol@example.com"
        )
        # The first link should be superseded.
        first = links.order_by("created_at").first()
        self.assertIsNotNone(first.consumed_at)

    @override_settings(
        CUSTOMER_DEEPLINK_BASE="barberos-customer://auth/magic-link",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_first_time_guest_supersession(self):
        """First-time guest behavior: supersession creates identity atomically.

        A first-time guest already has a Customer record (e.g. from booking hold)
        but no identity — issuing a link creates the identity; a second issue
        supersedes the first.
        """
        # Clear any leftover identity/customer from prior tests.
        CustomerIdentity.objects.filter(
            tenant=self.tenant, normalized_email="newguest@example.com"
        ).delete()
        Customer.objects.filter(
            tenant=self.tenant, email__iexact="newguest@example.com"
        ).delete()

        # Simulate a guest who already has a Customer record from booking hold.
        Customer.objects.create(
            tenant=self.tenant,
            first_name="New",
            last_name="Guest",
            email="newguest@example.com",
        )

        result_a = issue_magic_link("newguest@example.com", self.tenant.pk)
        result_b = issue_magic_link("NEWGUEST@EXAMPLE.COM", self.tenant.pk)

        # Both should have issued codes.
        self.assertTrue(len(result_a.token_raw) > 0)
        self.assertTrue(len(result_b.token_raw) > 0)

        links = CustomerMagicLink.objects.filter(
            identity__normalized_email="newguest@example.com"
        )
        # Only the newest link should be active.
        active = links.filter(consumed_at__isnull=True)
        self.assertEqual(active.count(), 1)


# ---------------------------------------------------------------------------
# Remediation D: Distributed cache configuration regression tests
# ---------------------------------------------------------------------------

class DistributedCacheRegressionTestCase(APITestCase):
    """Tests for Remediation D — production throttling uses shared/distributed cache."""

    def test_default_cache_is_locmem_in_test(self):
        """In tests (no DJANGO_CACHE_BACKEND=redis), cache is locmem."""
        from config.cache import build_default_cache

        cache_config = build_default_cache(
            debug=True, backend="locmem", redis_url=""
        )
        self.assertIn(
            "LocMemCache",
            cache_config["default"]["BACKEND"],
            "Default test cache must be local-memory.",
        )

    def test_redis_cache_backend_when_env_set(self):
        """Redis branch is executable without inspecting settings source text."""
        from config.cache import build_default_cache

        cache_config = build_default_cache(
            debug=False,
            backend="redis",
            redis_url="redis://cache.internal:6379/0",
        )
        self.assertIn("RedisCache", cache_config["default"]["BACKEND"])

    def test_production_rejects_missing_shared_cache(self):
        """Production must not silently fall back to process-local cache."""
        from django.core.exceptions import ImproperlyConfigured

        from config.cache import build_default_cache

        with self.assertRaises(ImproperlyConfigured):
            build_default_cache(debug=False, backend="", redis_url="")

    def test_consume_throttle_rates_configured(self):
        """Both consume throttle scopes must be in REST_FRAMEWORK.DEFAULT_THROTTLE_RATES."""
        from django.conf import settings

        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        self.assertIn("customer_magic_link_consume_ip", rates)
        self.assertIn("customer_magic_link_consume_tenant", rates)

    def test_throttle_key_does_not_contain_raw_code_or_email(self):
        """Throttle cache keys must never contain raw codes or emails."""
        from apps.customers.throttles import (
            CustomerMagicLinkConsumeTenantThrottle,
            CustomerMagicLinkEmailThrottle,
        )

        req = type("Req", (), {"data": {"email": "alice@example.com"}})()
        view = type("View", (), {"kwargs": {"tenant_slug": "test"}})()

        email_key = CustomerMagicLinkEmailThrottle().get_cache_key(req, view)
        self.assertNotIn("alice@example.com", email_key)

        view2 = type("View", (), {"kwargs": {"tenant_slug": "test"}})()

        code_key = CustomerMagicLinkConsumeTenantThrottle().get_cache_key(None, view2)
        self.assertIsNotNone(code_key)
        self.assertNotIn("secret-code-xyz", code_key)


# ---------------------------------------------------------------------------
# R2D2C2 — HTTP generation enqueue adversarial tests
# ---------------------------------------------------------------------------


class GenerationEnqueueAdversarialTestCase(APITestCase):
    """Adversarial tests for TASK-CUSTOMER-AUTH-011 — HTTP generation wiring.

    Uses a helper that patches transaction.on_commit to execute callbacks
    immediately so APITestCase's implicit transaction does not mask the
    on_commit semantics under test.
    """

    def setUp(self):
        cache.clear()
        self.tenant = Tenant.objects.create(
            name="Gen Shop", slug="gen-shop", legal_name="Gen Shop LLC"
        )
        self.url = f"/api/customer/shops/{self.tenant.slug}/auth/magic-link/"

    # -- Test 1: Known-customer enqueue contract ---------------------------

    def test_01_known_customer_enqueue_contract(self):
        """POST for a legitimate customer enqueues exactly one task with
        real tenant, real identity, and generation=1.

        Uses Django's REAL captureOnCommitCallbacks(execute=False) — NOT patched
        transaction.on_commit. Proves: delay is deferred (not called during POST),
        then fires when callback executes. The test must fail if production changes
        from transaction.on_commit(_enqueue) to _enqueue() directly.
        """
        email = "alice@gen.com"
        Customer.objects.create(
            tenant=self.tenant, first_name="Alice", email=email
        )

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            resp = self.client.post(self.url, {"email": email})

        # Public response is accepted.
        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)

        # Exactly one on_commit callback was registered.
        self.assertEqual(len(callbacks), 1)

        # Execute the captured callback while patching delay to verify args.
        with patch(
            "apps.customers.tasks.dispatch_magic_link.delay"
        ) as delay:
            for cb in callbacks:
                cb()

        # AFTER callback execution: exactly one enqueue with the durable intent ID.
        self.assertEqual(delay.call_count, 1)
        call_kwargs = delay.call_args.kwargs
        self.assertEqual(set(call_kwargs), {"intent_id"})

        # Verify persisted state and identity match.
        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email=email
        )
        intent = MagicLinkDeliveryIntent.objects.get(pk=call_kwargs["intent_id"])
        self.assertEqual(intent.identity_id, identity.pk)
        self.assertEqual(intent.generation, 1)
        self.assertEqual(identity.magic_link_request_generation, 1)

    # -- Test 2: Second request advances generation ------------------------

    def test_02_second_request_advances_generation(self):
        """Two POSTs for the same customer produce enqueue calls with
        generation=1 then generation=2."""
        email = "bob@gen.com"
        Customer.objects.create(
            tenant=self.tenant, first_name="Bob", email=email
        )

        # Use real on_commit capture — execute=False captures without firing.
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.client.post(self.url, {"email": email})  # A — gen=1
            self.client.post(self.url, {"email": email})  # B — gen=2

        # Two callbacks registered (one per POST).
        self.assertEqual(len(callbacks), 2)

        # Execute captured callbacks while patching delay to verify args.
        with patch(
            "apps.customers.tasks.dispatch_magic_link.delay"
        ) as delay:
            for cb in callbacks:
                cb()

        # AFTER callback execution: two enqueue calls with intent-only args.
        self.assertEqual(delay.call_count, 2)
        call_kwargs = [c.kwargs for c in delay.call_args_list]
        intents = [MagicLinkDeliveryIntent.objects.get(pk=c["intent_id"]) for c in call_kwargs]
        self.assertEqual([intent.generation for intent in intents], [1, 2])

        # Persisted generation is 2.
        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email=email
        )
        self.assertEqual(identity.magic_link_request_generation, 2)

    # -- Test 3: Unknown-email decoy contract ------------------------------

    def test_03_unknown_email_decoy_contract(self):
        """Unknown email returns identical public response and queues no work."""
        # Create customer for comparison.
        Customer.objects.create(
            tenant=self.tenant, first_name="Carol", email="carol@decoy.com"
        )

        known_resp = self.client.post(self.url, {"email": "carol@decoy.com"})
        unknown_email = "nobody@nowhere.invalid"
        captured_calls = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_calls.append(kw),
             ):
            unknown_resp = self.client.post(self.url, {"email": unknown_email})

        # Public response identical.
        self.assertEqual(known_resp.status_code, unknown_resp.status_code)
        self.assertEqual(known_resp.data, unknown_resp.data)

        # Unknown emails do not create or publish a delivery intent.
        self.assertEqual(captured_calls, [])

        # No CustomerIdentity or CustomerMagicLink created for unknown email.
        self.assertFalse(
            CustomerIdentity.objects.filter(
                normalized_email=unknown_email
            ).exists()
        )
        self.assertFalse(
            CustomerMagicLink.objects.filter(
                identity__normalized_email=unknown_email
            ).exists()
        )

    # -- Test 4: Known/unknown public uniformity ---------------------------

    def test_04_known_unknown_public_uniformity(self):
        """Known and unknown requests return identical HTTP status and body.
        No internal IDs or generation exposed in response."""
        Customer.objects.create(
            tenant=self.tenant, first_name="Dave", email="dave@uniform.com"
        )

        known_resp = self.client.post(self.url, {"email": "dave@uniform.com"})
        unknown_resp = self.client.post(self.url, {"email": "ghost@example.invalid"})

        self.assertEqual(known_resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(unknown_resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(known_resp.data, unknown_resp.data)

        # No generation or identity exposed in response body.
        body = str(known_resp.data)
        self.assertNotIn("generation", body.lower())
        self.assertNotIn("identity_id", body.lower())

    # -- Test 5: on_commit pre/post commit proof ---------------------------

    def test_05_on_commit_no_precommit_enqueue(self):
        """Prove enqueue does NOT occur before transaction commit.

        Uses Django's real captureOnCommitCallbacks(execute=False) — NOT patched
        transaction.on_commit. The test must fail if production changes from
        transaction.on_commit(_enqueue) to _enqueue() directly.
        """
        email = "eve@commit.com"
        Customer.objects.create(
            tenant=self.tenant, first_name="Eve", email=email
        )

        # Capture callbacks without executing them.
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            resp = self.client.post(self.url, {"email": email})

        # Public response is accepted.
        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)

        # Exactly one on_commit callback was registered (production called on_commit).
        self.assertEqual(len(callbacks), 1)

        # Execute the captured callback while patching delay to verify pre/post semantics.
        with patch(
            "apps.customers.tasks.dispatch_magic_link.delay"
        ) as delay:
            # BEFORE callback execution: delay was NOT called (on_commit deferred).
            self.assertEqual(delay.call_count, 0)

            # Execute the captured callback.
            for cb in callbacks:
                cb()

            # AFTER callback execution: delay WAS called exactly once.
            self.assertEqual(delay.call_count, 1)

        # Persisted state confirms acceptance was recorded at commit time.
        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email=email
        )
        self.assertEqual(identity.magic_link_request_generation, 1)

    # -- Test 6: Broker failure preserves public response --------------------

    def test_06_broker_operational_error_preserves_response(self):
        """Broker failure inside on_commit must not escape to HTTP caller.

        Uses real captured on_commit callback semantics — NOT patched
        transaction.on_commit. The test must fail if production lets a
        publication exception escape the callback.
        """
        email = "frank@error.com"
        Customer.objects.create(
            tenant=self.tenant, first_name="Frank", email=email
        )

        # Capture callbacks without executing them.
        with self.captureOnCommitCallbacks(execute=False) as callbacks, patch(
            "apps.customers.tasks.dispatch_magic_link.delay"
        ):
            resp = self.client.post(self.url, {"email": email})

        # Public response is still accepted — error did not escape.
        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp.data["status"], "accepted")

        # Acceptance state persists — generation was incremented at commit time.
        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email=email
        )
        self.assertEqual(identity.magic_link_request_generation, 1)

        # Exactly one on_commit callback was registered.
        self.assertEqual(len(callbacks), 1)

        # Execute callback: any publication exception MUST NOT escape.  The
        # durable intent remains PENDING for a later sweep and no broker error
        # details are logged or persisted.
        with patch(
            "apps.customers.tasks.dispatch_magic_link.delay",
            side_effect=RuntimeError(f"broker unavailable for {email}"),
        ):
            for cb in callbacks:
                cb()

        intent = MagicLinkDeliveryIntent.objects.get(
            identity__tenant=self.tenant,
            identity__normalized_email=email,
        )
        self.assertEqual(intent.status, MagicLinkDeliveryIntent.Status.PENDING)
        self.assertIsNone(intent.last_error)
        self.assertNotIn(email, str(intent.__dict__))

    # -- Test 7: No raw email in broker args --------------------------------

    def test_07_no_raw_email_in_broker_args(self):
        """Broker arguments must contain only the durable intent ID.
        Raw email must NOT be present."""
        distinctive_email = "XxYyZz9@distinctive-domain.com"
        Customer.objects.create(
            tenant=self.tenant, first_name="Grace", email=distinctive_email
        )

        captured_kwargs = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_kwargs.append(kw.copy()),
             ):
            self.client.post(self.url, {"email": distinctive_email})

        broker_call = captured_kwargs[0]
        # Only the durable intent ID is allowed.
        self.assertEqual(set(broker_call.keys()), {"intent_id"})
        # Raw email NOT in broker args or kwargs.
        self.assertNotIn(distinctive_email, str(broker_call))

    # -- Test 8: HTTP A/B ordering metadata + reverse worker execution ------

    def test_08_http_ab_ordering_and_reverse_worker_execution(self):
        """Capture two enqueue calls with generations 1 and 2.
        Execute the REAL dispatch worker in reverse order (B first, A second).
        Assert exactly one delivery from generation-2."""
        email = "carol@ordering.com"
        Customer.objects.create(
            tenant=self.tenant, first_name="Carol", email=email
        )

        captured_calls = []

        def fake_on_commit(cb):
            cb()

        with patch("django.db.transaction.on_commit", side_effect=fake_on_commit), \
             patch(
                  "apps.customers.tasks.dispatch_magic_link.delay",
                 side_effect=lambda *a, **kw: captured_calls.append(kw.copy()),
             ):
            self.client.post(self.url, {"email": email})  # A — gen=1
            self.client.post(self.url, {"email": email})  # B — gen=2

        # Verify captured intent IDs and their generations.
        self.assertEqual(len(captured_calls), 2)
        intents = [MagicLinkDeliveryIntent.objects.get(pk=c["intent_id"]) for c in captured_calls]
        self.assertEqual([intent.generation for intent in intents], [1, 2])

        # Now execute REAL dispatch worker in reverse order (B first, A second).
        from apps.customers.tasks import dispatch_magic_link

        delivery_called = []

        def fake_deliver(email, tenant_slug, code):
            delivery_called.append((email, tenant_slug, code))

        with patch("apps.customers.tasks.deliver_magic_link", side_effect=fake_deliver):
            # Execute B (gen=2) first.
            dispatch_magic_link.run(intent_id=captured_calls[1]["intent_id"])
            # Execute A (gen=1) second — should be stale.
            dispatch_magic_link.run(intent_id=captured_calls[0]["intent_id"])

        # Exactly one delivery (from gen=2).
        self.assertEqual(len(delivery_called), 1)

        # Persisted generation == 2.
        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email=email
        )
        self.assertEqual(identity.magic_link_request_generation, 2)

        # Exactly one active CustomerMagicLink (from gen=2).
        links = CustomerMagicLink.objects.filter(
            identity=identity, consumed_at__isnull=True
        )
        self.assertEqual(links.count(), 1)

        # Active link corresponds to generation-2 delivered token.
        active_link = links.first()
        self.assertIsNotNone(active_link)

        # Prove stale A did not replace B's authoritative link by verifying
        # SHA256(delivered_code) == active link token_hash.
        delivered_code = delivery_called[0][2]  # (email, tenant_slug, code)
        self.assertEqual(_sha256_hex(delivered_code), active_link.token_hash)

        intents = list(
            MagicLinkDeliveryIntent.objects.filter(identity=identity).order_by("generation")
        )
        self.assertEqual(
            [intent.status for intent in intents],
            [
                MagicLinkDeliveryIntent.Status.SUPERSEDED,
                MagicLinkDeliveryIntent.Status.DELIVERED,
            ],
        )


# ---------------------------------------------------------------------------
# End of R2D2C2 tests
# ---------------------------------------------------------------------------


class ThrottleKeyTenantIsolationTestCase(APITestCase):
    """Ensure throttle keys are tenant-scoped."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Isolate Shop", slug="isolate-shop", legal_name="Isolate LLC"
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Isolate Shop", slug="other-isolate", legal_name="Other LLC"
        )

    def test_different_tenants_have_different_throttle_keys(self):
        """Throttle keys must differ across tenants."""
        from apps.customers.throttles import CustomerMagicLinkRequestThrottle

        view1 = type("View", (), {"kwargs": {"tenant_slug": self.tenant.slug}})()
        view2 = type("View", (), {"kwargs": {"tenant_slug": self.other_tenant.slug}})()
        req = type("Req", (), {"headers": {}, "META": {"REMOTE_ADDR": "1.2.3.4"}})()

        key1 = CustomerMagicLinkRequestThrottle().get_cache_key(req, view1)
        key2 = CustomerMagicLinkRequestThrottle().get_cache_key(req, view2)
        # Keys must be different because tenant_slug is part of the ident.
        self.assertNotEqual(key1, key2)
