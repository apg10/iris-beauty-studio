"""R2B1B — X-Forwarded-For must not influence Customer auth throttle identity.

Tests A-D prove that changing HTTP_X_FORWARDED_FOR while keeping REMOTE_ADDR
constant never changes the throttle identity or creates new throttle buckets.
"""

from __future__ import annotations

from django.core.cache import caches
from django.test import SimpleTestCase, override_settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APITestCase
from rest_framework.views import APIView

from apps.customers.throttles import (
    CustomerMagicLinkConsumeIPThrottle,
    CustomerMagicLinkRequestThrottle,
    _TenantThrottle,
)

TEST_REDIS_URL = "redis://127.0.0.1:6380/15"
REDIS_TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": TEST_REDIS_URL,
        "KEY_PREFIX": "barberos-r2b1b-test",
        "VERSION": 42,
    }
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _FakeTenantView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    def __init__(self, tenant_slug: str):
        super().__init__()
        self.kwargs = {"tenant_slug": tenant_slug}

    def get(self, request):
        return Response({"ok": True})


def _make_throttle(rate: str, throttle_cls=None) -> _TenantThrottle:
    """Create a throttle instance with a given rate and optional class."""
    if throttle_cls is None:
        throttle_cls = CustomerMagicLinkRequestThrottle
    t = throttle_cls()
    t.rate = rate
    t.num_requests, t.duration = t.parse_rate(rate)
    return t


def _make_request(
    remote_addr: str,
    x_forwarded_for: str | None = None,
) -> object:
    """Build a minimal request-like object with the given META."""
    meta: dict[str, object] = {"REMOTE_ADDR": remote_addr}
    if x_forwarded_for is not None:
        meta["HTTP_X_FORWARDED_FOR"] = x_forwarded_for

    class FakeRequest:
        data: dict = {}
        headers: dict = {}
        META = meta  # type: ignore[assignment]

    return FakeRequest()


# ---------------------------------------------------------------------------
# TEST A — XFF SPOOFING CANNOT CHANGE IDENTITY
# ---------------------------------------------------------------------------


class TestA_XffSpoofingCannotChangeIdentity(APITestCase):
    """Prove get_ident returns REMOTE_ADDR regardless of X-Forwarded-For."""

    def test_get_ident_returns_remote_addr_not_xff(self):
        """get_ident(request) == REMOTE_ADDR even when XFF is set."""
        remote = "10.20.30.40"
        xff = "99.99.99.99"
        request = _make_request(remote_addr=remote, x_forwarded_for=xff)
        throttle = _make_throttle("5/hour")

        ident = throttle.get_ident(request)

        self.assertEqual(ident, remote)
        self.assertNotEqual(ident, xff)

    def test_get_ident_returns_remote_addr_when_xff_absent(self):
        """get_ident works correctly when XFF is not present."""
        remote = "1.2.3.4"
        request = _make_request(remote_addr=remote, x_forwarded_for=None)
        throttle = _make_throttle("5/hour")

        ident = throttle.get_ident(request)

        self.assertEqual(ident, remote)

    def test_two_requests_same_remote_different_xff_same_identity(self):
        """Two requests with same REMOTE_ADDR but different XFF produce identical identity."""
        remote = "10.20.30.40"
        xff_a = "99.99.99.99"
        xff_b = "88.88.88.88"

        req_a = _make_request(remote_addr=remote, x_forwarded_for=xff_a)
        req_b = _make_request(remote_addr=remote, x_forwarded_for=xff_b)

        throttle = _make_throttle("5/hour")

        ident_a = throttle.get_ident(req_a)
        ident_b = throttle.get_ident(req_b)

        self.assertEqual(ident_a, ident_b)
        self.assertEqual(ident_a, remote)


# ---------------------------------------------------------------------------
# TEST B — THROTTLE KEY CANNOT BE ROTATED WITH XFF
# ---------------------------------------------------------------------------


class TestB_ThrottleKeyCannotBeRotated(APITestCase):
    """Prove the throttle cache key is identical regardless of XFF."""

    def test_same_tenant_same_remote_different_xff_same_key(self):
        """CustomerMagicLinkRequestThrottle produces the same key with different XFF."""
        tenant_slug = "acme"
        remote = "10.20.30.40"
        view = _FakeTenantView(tenant_slug)

        req_a = _make_request(remote_addr=remote, x_forwarded_for="99.99.99.99")
        req_b = _make_request(remote_addr=remote, x_forwarded_for="88.88.88.88")
        req_c = _make_request(remote_addr=remote, x_forwarded_for=None)

        throttle = CustomerMagicLinkRequestThrottle()

        key_a = throttle.get_cache_key(req_a, view)
        key_b = throttle.get_cache_key(req_b, view)
        key_c = throttle.get_cache_key(req_c, view)

        self.assertEqual(key_a, key_b)
        self.assertEqual(key_b, key_c)
        # Verify REMOTE_ADDR is embedded in the key
        self.assertIn(remote, key_a)


# ---------------------------------------------------------------------------
# TEST C — LIMIT CANNOT BE BYPASSED (no monkeypatch — uses production path)
# ---------------------------------------------------------------------------


@override_settings(CACHES=REDIS_TEST_CACHES, DEBUG=True)
class TestC_LimitCannotBeBypassedViaXFF(SimpleTestCase):
    """Prove rotating XFF does not create new throttle buckets (real Redis).

    Uses the ACTUAL CustomerMagicLinkRequestThrottle.get_cache_key() — no
    monkeypatching.  The full path get_ident → get_cache_key → allow_request →
    Redis is exercised end-to-end.
    """

    def setUp(self):
        self.redis = __import__("redis").Redis.from_url(TEST_REDIS_URL)
        try:
            self.redis.ping()
        except Exception:  # noqa: BLE001
            self.skipTest("real Redis unavailable")
        # Force cache backend refresh under override_settings so _uses_redis_cache()
        # sees the new Redis backend (not the LocMemCache cached at import time).
        caches.close_all()
        self.tenant_slug = "acme"
        self.remote_addr = "10.20.30.40"

    def tearDown(self):
        # Clean up the exact production-derived key from this test
        if hasattr(self, "redis_key"):
            self.redis.delete(self.redis_key)

    def test_rotating_xff_does_not_bypass_limit(self):
        """Sending 5 requests with different XFF from same REMOTE_ADDR all share one bucket.

        The configured limit for customer_magic_link_request is 5/hour.
        All 5 requests must go to the same throttle bucket; request 6 must be rejected.
        """
        view = _FakeTenantView(self.tenant_slug)

        throttle = CustomerMagicLinkRequestThrottle()
        throttle.rate = "5/hour"
        throttle.num_requests, throttle.duration = throttle.parse_rate("5/hour")

        # Capture the ACTUAL production-derived key from the first request
        req_first = _make_request(remote_addr=self.remote_addr, x_forwarded_for=None)
        logical_key = throttle.get_cache_key(req_first, view)
        backend = caches["default"]
        self.redis_key = backend.make_and_validate_key(logical_key)

        # Clean up any leftover data from prior test runs (same tenant + same remote_addr)
        self.redis.delete(self.redis_key)

        allowed_count = 0

        for i in range(6):
            req = _make_request(remote_addr=self.remote_addr, x_forwarded_for=f"192.168.{i}.1")
            # Use the REAL get_cache_key — no monkeypatch
            key = throttle.get_cache_key(req, view)
            self.assertIn(self.remote_addr, key, "REMOTE_ADDR must be in the production-derived key")
            result = throttle.allow_request(req, view)
            if result:
                allowed_count += 1

        # --- Rate boundary proof ---
        self.assertEqual(allowed_count, 5, "Exactly 5 requests should be allowed regardless of XFF rotation")

        # --- Redis counter proof (no mocks) ---
        raw_value = self.redis.get(self.redis_key)
        self.assertIsNotNone(raw_value, "Redis counter must exist for the production throttle key")
        self.assertEqual(int(raw_value), 6, f"Counter should equal total attempts (6), got {raw_value}")
        ttl = self.redis.ttl(self.redis_key)
        self.assertGreater(ttl, 0, f"TTL must be > 0, got {ttl}")

        # --- Exactly one key exists for this identity ---
        matching_keys = list(self.redis.scan_iter(f"barberos-r2b1b-test:*{self.remote_addr}*"))
        self.assertEqual(len(matching_keys), 1, f"Exactly one Redis key must exist for this identity, found {len(matching_keys)}")


# ---------------------------------------------------------------------------
# TEST D — CONSUME IP THROTTLE (no monkeypatch — uses production path)
# ---------------------------------------------------------------------------


@override_settings(CACHES=REDIS_TEST_CACHES, DEBUG=True)
class TestD_ConsumeIPThrottleXFFBehavior(SimpleTestCase):
    """Prove CustomerMagicLinkConsumeIPThrottle also ignores XFF (real Redis).

    Uses the ACTUAL CustomerMagicLinkConsumeIPThrottle.get_cache_key() — no
    monkeypatching.  The full path get_ident → get_cache_key → allow_request →
    Redis is exercised end-to-end.
    """

    def setUp(self):
        self.redis = __import__("redis").Redis.from_url(TEST_REDIS_URL)
        try:
            self.redis.ping()
        except Exception:  # noqa: BLE001
            self.skipTest("real Redis unavailable")
        # Force cache backend refresh under override_settings so _uses_redis_cache()
        # sees the new Redis backend (not the LocMemCache cached at import time).
        caches.close_all()
        self.tenant_slug = "acme"
        self.remote_addr = "10.20.30.40"

    def tearDown(self):
        if hasattr(self, "redis_key"):
            self.redis.delete(self.redis_key)

    def test_consume_ip_throttle_ignores_xff(self):
        """Different XFF values + same REMOTE_ADDR produce the same identity/bucket."""
        view = _FakeTenantView(self.tenant_slug)

        throttle = CustomerMagicLinkConsumeIPThrottle()
        throttle.rate = "10/hour"
        throttle.num_requests, throttle.duration = throttle.parse_rate("10/hour")

        # Capture the ACTUAL production-derived key from the first request
        req_first = _make_request(remote_addr=self.remote_addr, x_forwarded_for=None)
        logical_key = throttle.get_cache_key(req_first, view)
        backend = caches["default"]
        self.redis_key = backend.make_and_validate_key(logical_key)

        allowed_count = 0

        for i in range(12):
            req = _make_request(remote_addr=self.remote_addr, x_forwarded_for=f"172.16.{i}.1")
            # Use the REAL get_cache_key — no monkeypatch
            key = throttle.get_cache_key(req, view)
            self.assertIn(self.remote_addr, key, "REMOTE_ADDR must be in the production-derived key")
            result = throttle.allow_request(req, view)
            if result:
                allowed_count += 1

        # --- Rate boundary proof ---
        self.assertEqual(allowed_count, 10, "Exactly 10 requests should be allowed regardless of XFF rotation")

        # --- Redis counter proof (no mocks) ---
        raw_value = self.redis.get(self.redis_key)
        self.assertIsNotNone(raw_value, "Redis counter must exist for the production throttle key")
        self.assertEqual(int(raw_value), 12, f"Counter should equal total attempts (12), got {raw_value}")
        ttl = self.redis.ttl(self.redis_key)
        self.assertGreater(ttl, 0, f"TTL must be > 0, got {ttl}")

        # --- Exactly one key exists for this identity ---
        matching_keys = list(self.redis.scan_iter(f"barberos-r2b1b-test:*{self.remote_addr}*"))
        self.assertEqual(len(matching_keys), 1, f"Exactly one Redis key must exist for this identity, found {len(matching_keys)}")
