"""Real Redis integration tests for Customer auth fixed-window throttles."""

from __future__ import annotations

import os
import threading
import uuid
from queue import Queue

import redis
from django.core.cache import cache, caches
from django.test import SimpleTestCase, override_settings
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from apps.customers.throttles import _TenantThrottle

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6380/15")
REDIS_TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": TEST_REDIS_URL,
        "KEY_PREFIX": "barberos-atomic-test",
        "VERSION": 9,
    }
}


class _ConcreteThrottle(_TenantThrottle):
    scope = "customer_magic_link_request"


class _EndpointThrottle(_TenantThrottle):
    scope = "customer_magic_link_request"

    def get_cache_key(self, request, view):
        return request.headers["X-Atomic-Throttle-Key"]


class _EndpointThrottleView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [_EndpointThrottle]

    def get(self, request):
        return Response({"ok": True})


def _make_throttle(rate: str) -> _ConcreteThrottle:
    throttle = _ConcreteThrottle()
    throttle.rate = rate
    throttle.num_requests, throttle.duration = throttle.parse_rate(rate)
    throttle.cache_format = "throttle:%(scope)s:%(ident)s"
    return throttle


@override_settings(CACHES=REDIS_TEST_CACHES, DEBUG=True)
class AtomicRedisThrottleTest(SimpleTestCase):
    """Exercise the production RedisCache path with a real isolated Redis DB."""

    def setUp(self):
        self.redis = redis.Redis.from_url(TEST_REDIS_URL)
        try:
            self.redis.ping()
        except redis.RedisError as exc:
            self.skipTest(f"real Redis unavailable: {exc}")

        self.key = f"customer-auth-atomic-{uuid.uuid4().hex}"
        self.backend = caches["default"]
        self.redis_key = self.backend.make_and_validate_key(self.key)
        self.redis.delete(self.redis_key)

    def tearDown(self):
        self.redis.delete(self.redis_key)

    def _allow(self, throttle: _ConcreteThrottle) -> bool:
        throttle.get_cache_key = lambda request, view: self.key
        return throttle.allow_request(None, None)

    def test_counter_uses_django_prefix_version_and_first_ttl(self):
        self.assertTrue(self._allow(_make_throttle("5/hour")))
        self.assertIsNotNone(self.redis.get(self.redis_key))
        self.assertIsNone(self.redis.get(self.key))
        self.assertGreater(self.redis.ttl(self.redis_key), 0)
        self.assertLessEqual(self.redis.ttl(self.redis_key), 3600)

    def test_limit_boundary_allows_n_and_rejects_n_plus_one(self):
        throttle = _make_throttle("3/hour")
        self.assertTrue(self._allow(throttle))
        self.assertTrue(self._allow(throttle))
        self.assertTrue(self._allow(throttle))
        self.assertFalse(self._allow(throttle))
        self.assertEqual(cache.get(self.key), 4)

    def test_concurrent_workers_share_atomic_counter_without_lost_updates(self):
        worker_count = 20
        limit = 5
        barrier = threading.Barrier(worker_count)
        outcomes: Queue[bool] = Queue()

        def request_slot():
            throttle = _make_throttle(f"{limit}/hour")
            throttle.get_cache_key = lambda request, view: self.key
            barrier.wait(timeout=10)
            outcomes.put(throttle.allow_request(None, None))

        workers = [threading.Thread(target=request_slot) for _ in range(worker_count)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=15)

        self.assertFalse(any(worker.is_alive() for worker in workers))
        results = [outcomes.get_nowait() for _ in range(worker_count)]
        self.assertEqual(sum(results), limit)
        self.assertEqual(cache.get(self.key), worker_count)
        self.assertGreater(self.redis.ttl(self.redis_key), 0)

    def test_redis_operation_failure_does_not_use_parent_throttle(self):
        throttle = _make_throttle("5/hour")
        throttle.get_cache_key = lambda request, view: self.key
        with self.settings(CACHES=REDIS_TEST_CACHES, DEBUG=False):
            original_get_client = throttle._get_redis_client
            try:
                throttle._get_redis_client = lambda key: (_ for _ in ()).throw(
                    redis.ConnectionError("unavailable")
                )
                self.assertFalse(throttle.allow_request(None, None))
            finally:
                throttle._get_redis_client = original_get_client


# ---------------------------------------------------------------------------
# Focused tests for R2A1E: get_client + eval + fail-closed
# ---------------------------------------------------------------------------

from unittest.mock import MagicMock, patch

from django.test import override_settings


@override_settings(CACHES=REDIS_TEST_CACHES, DEBUG=True)
class TestGetClientAndEval(SimpleTestCase):
    """R2A1E focused tests: get_client called, eval invoked, fail-closed."""

    def setUp(self):
        self.redis = redis.Redis.from_url(TEST_REDIS_URL)
        try:
            self.redis.ping()
        except redis.RedisError as exc:
            self.skipTest(f"real Redis unavailable: {exc}")
        self.key = f"r2a1e-test-{uuid.uuid4().hex}"
        self.redis.delete(self.key)

    def tearDown(self):
        self.redis.delete(self.key)

    def test_get_client_returns_instance_not_class(self):
        """F-001: get_client(key, write=True) returns a usable Redis instance."""
        throttle = _make_throttle("5/hour")
        result = throttle._get_redis_client(self.key)
        self.assertIsNotNone(result)
        # Must be an instance, not a class
        self.assertNotIsInstance(result, type)
        # Must have eval method callable on it
        self.assertTrue(hasattr(result, "eval"))

    def test_eval_is_invoked_on_obtained_client(self):
        """F-001: eval() is called on the client returned by get_client.

        Note: the key passed to eval is the Django-transformed key
        (make_and_validate_key), not the raw logical key.  R2A1F added this
        transformation so KEY_PREFIX and VERSION are applied before any Redis
        operation.
        """
        throttle = _make_throttle("5/hour")
        mock_client = MagicMock()
        mock_client.eval.return_value = 1

        with patch.object(
            throttle, "_get_redis_client", return_value=mock_client
        ):
            throttle.get_cache_key = lambda request, view: self.key
            throttle.allow_request(None, None)

        mock_client.eval.assert_called_once()
        call_args = mock_client.eval.call_args
        # First positional arg is the Lua script
        self.assertIn("redis.call('INCR'", call_args[0][0])
        # The key argument is the transformed (prefix+version) key, not raw.
        backend = caches["default"]
        expected_key = backend.make_and_validate_key(self.key)
        self.assertEqual(call_args[0][1:], (1, expected_key, "3600"))

    def test_production_get_client_none_raises_runtime_error_not_parent_fallback(self):
        """F-002: When get_client returns None, raise RuntimeError → fail closed."""
        throttle = _make_throttle("5/hour")
        with patch.object(
            throttle, "_get_redis_client", return_value=None
        ):
            throttle.get_cache_key = lambda request, view: self.key
            with self.settings(CACHES=REDIS_TEST_CACHES, DEBUG=False):
                result = throttle.allow_request(None, None)
                self.assertFalse(result)

    @override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
    def test_development_locmem_uses_parent_fallback(self):
        """Dev/test LocMem continues to use DRF parent allow_request."""
        throttle = _make_throttle("5/hour")
        with patch.object(
            throttle, "allow_request", wraps=throttle.allow_request
        ):
            # When cache is LocMemCache, _uses_redis_cache() returns False
            # and DEBUG=True allows super().allow_request()
            throttle.get_cache_key = lambda request, view: self.key
            result = throttle.allow_request(None, None)
            # Should not raise; LocMem path goes to parent
            self.assertTrue(result)

    def test_production_non_redis_cache_fails_closed(self):
        """F-002: Production with non-Redis cache fails closed."""
        throttle = _make_throttle("5/hour")
        throttle.get_cache_key = lambda request, view: self.key
        with self.settings(
            CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
            DEBUG=False,
        ):
                result = throttle.allow_request(None, None)
                self.assertFalse(result)

    def test_real_redis_n_plus_one_returns_429_not_500(self):
        view = _EndpointThrottleView.as_view()
        factory = APIRequestFactory()
        for _ in range(5):
            response = view(
                factory.get("/atomic", HTTP_X_ATOMIC_THROTTLE_KEY=self.key)
            )
            self.assertEqual(response.status_code, 200)
        response = view(factory.get("/atomic", HTTP_X_ATOMIC_THROTTLE_KEY=self.key))
        self.assertEqual(response.status_code, 429)

    def test_atomic_failure_returns_429_not_500(self):
        view = _EndpointThrottleView.as_view()
        factory = APIRequestFactory()
        with patch.object(_EndpointThrottle, "_get_redis_client", return_value=None):
            response = view(
                factory.get("/atomic", HTTP_X_ATOMIC_THROTTLE_KEY=self.key)
            )
        self.assertEqual(response.status_code, 429)


# ---------------------------------------------------------------------------
# R2A1F: Real-Redis proof that Django cache-key transformation (prefix/version)
# is applied before any Redis operation on the atomic path.
# ---------------------------------------------------------------------------

@override_settings(CACHES=REDIS_TEST_CACHES, DEBUG=True)
class TestPrefixVersionTransformation(SimpleTestCase):
    """Prove make_and_validate_key transforms the logical key before Redis use."""

    def setUp(self):
        self.redis = redis.Redis.from_url(TEST_REDIS_URL)
        try:
            self.redis.ping()
        except redis.RedisError as exc:
            self.skipTest(f"real Redis unavailable: {exc}")
        # Clean any previous test data on DB 15
        for k in self.redis.scan_iter("barberos-atomic-test:*"):
            self.redis.delete(k)

    def test_atomic_throttle_operates_with_non_default_prefix_version(self):
        """R2A1F-1: Atomic throttle works when KEY_PREFIX != default and VERSION != 0."""
        throttle = _make_throttle("5/hour")
        logical_key = f"r2a1f-prefix-test-{uuid.uuid4().hex}"
        throttle.get_cache_key = lambda request, view: logical_key
        # Should succeed without raising
        self.assertTrue(throttle.allow_request(None, None))
        # The transformed key must exist in Redis
        backend = caches["default"]
        transformed = backend.make_and_validate_key(logical_key)
        self.assertIsNotNone(self.redis.get(transformed))

    def test_redis_key_contains_same_transformed_key_as_django_generates(self):
        """R2A1F-2: The Redis key used by eval() == backend.make_and_validate_key(key)."""
        throttle = _make_throttle("5/hour")
        logical_key = f"r2a1f-match-test-{uuid.uuid4().hex}"
        throttle.get_cache_key = lambda request, view: logical_key

        # Capture what make_and_validate_key produces
        backend = caches["default"]
        expected_redis_key = backend.make_and_validate_key(logical_key)

        # Perform the atomic throttle operation (which calls eval with the key)
        self.assertTrue(throttle.allow_request(None, None))

        # Verify the key actually exists in Redis under the transformed name
        self.assertIsNotNone(self.redis.get(expected_redis_key))
        # Verify the raw logical key does NOT exist as a top-level key
        self.assertIsNone(self.redis.get(logical_key))

    def test_different_prefix_version_produces_isolated_redis_key(self):
        """R2A1F-3: A different prefix/version yields an isolated Redis key."""
        # Create a second cache with different prefix/version
        alt_caches = {
            "default": {
                "BACKEND": "django.core.cache.backends.redis.RedisCache",
                "LOCATION": TEST_REDIS_URL,
                "KEY_PREFIX": "alt-prefix:",
                "VERSION": 99,
            }
        }
        logical_key = f"r2a1f-isolated-test-{uuid.uuid4().hex}"

        with override_settings(CACHES=REDIS_TEST_CACHES):
            backend_main = caches["default"]
            key_main = backend_main.make_and_validate_key(logical_key)
            self.assertTrue(self._allow_throttle(threshold=5, logical_key=logical_key))
            self.assertIsNotNone(self.redis.get(key_main))

        with override_settings(CACHES=alt_caches):
            backend_alt = caches["default"]
            key_alt = backend_alt.make_and_validate_key(logical_key)
            # key_alt must differ from key_main
            self.assertNotEqual(key_alt, key_main)
            # The alt key should not contain data written under main prefix
            self.assertIsNone(self.redis.get(key_alt))

    def _allow_throttle(self, threshold: int, logical_key: str) -> bool:
        """Helper that allows `threshold` requests for a given logical key."""
        throttle = _make_throttle(f"{threshold}/hour")
        throttle.get_cache_key = lambda request, view: logical_key
        return throttle.allow_request(None, None)

    def test_raw_logical_key_not_used_as_redis_storage_key(self):
        """R2A1F-4: The raw untransformed logical key is not used as the Redis storage key."""
        throttle = _make_throttle("5/hour")
        logical_key = f"r2a1f-raw-test-{uuid.uuid4().hex}"
        throttle.get_cache_key = lambda request, view: logical_key

        # Perform an atomic operation
        self.assertTrue(throttle.allow_request(None, None))

        # The raw key should NOT exist as a top-level Redis key
        self.assertIsNone(self.redis.get(logical_key))

        # But the transformed key SHOULD exist
        backend = caches["default"]
        transformed = backend.make_and_validate_key(logical_key)
        self.assertIsNotNone(self.redis.get(transformed))


# ---------------------------------------------------------------------------
# R2A1G: Real Redis concurrency integration test — no mocks whatsoever.
#
# This test exercises the actual production atomic Redis path with multiple
# concurrent workers against real Redis.  It proves that the Lua INCR+EXPIRE
# script correctly accumulates every increment even when threads call
# allow_request() simultaneously.
#
# WHY THIS TEST CANNOT BE SATISFIED BY MOCKS:
#   A MagicMock.eval(counter) simply returns a predetermined value — it has
#   no shared mutable state, no atomicity guarantees, and no Redis server
#   to serialize access.  A lost-update bug (e.g., two threads reading the
#   same counter value before either writes back) would be invisible because
#   each mock invocation is independent.  Only a real Redis instance running
#   the actual Lua script can demonstrate that INCR+EXPIRE within EVAL
#   prevents lost updates under true concurrency.
# ---------------------------------------------------------------------------

@override_settings(CACHES=REDIS_TEST_CACHES, DEBUG=True)
class TestRealRedisConcurrency(SimpleTestCase):
    """Real-Redis concurrency proof for the atomic throttle (F-004 / R2A1G)."""

    # ----- configurable parameters ----------------------------------------
    LIMIT = 10          # N: maximum allowed requests in the window
    WORKERS = 40        # M: total concurrent attempts (M > N)

    def setUp(self):
        self.redis = redis.Redis.from_url(TEST_REDIS_URL)
        try:
            self.redis.ping()
        except redis.RedisError as exc:
            self.skipTest(f"real Redis unavailable: {exc}")

        self.logical_key = f"r2a1g-concurrency-{uuid.uuid4().hex}"
        backend = caches["default"]
        self.transformed_key = backend.make_and_validate_key(self.logical_key)
        # Ensure clean state — delete only our test key, not the whole DB
        self.redis.delete(self.transformed_key)

    def tearDown(self):
        self.redis.delete(self.transformed_key)

    def _spawn_worker(self, throttle: _ConcreteThrottle, barrier: threading.Barrier, outcomes: Queue[bool]):
        """Worker that waits at the barrier then calls allow_request exactly once."""
        throttle.get_cache_key = lambda request, view: self.logical_key
        barrier.wait(timeout=10)
        outcomes.put(throttle.allow_request(None, None))

    def test_no_lost_updates_exact_rate_boundary_and_ttl_exists(self):
        """R2A1G Proof A + B + C + D combined.

        - Proof A (No Lost Updates):  final Redis counter == M
        - Proof B (Exact Rate Boundary): allowed == N, rejected == M - N
        - Proof C (TTL Exists):          TTL > 0 on the key
        - Proof D (Shared State):        all workers hit the same Redis key
        """
        limit = self.LIMIT
        worker_count = self.WORKERS

        throttle = _make_throttle(f"{limit}/hour")
        barrier = threading.Barrier(worker_count)
        outcomes: Queue[bool] = Queue()

        # Launch all workers
        workers = [
            threading.Thread(target=self._spawn_worker, args=(throttle, barrier, outcomes))
            for _ in range(worker_count)
        ]
        for w in workers:
            w.start()
        for w in workers:
            w.join(timeout=15)

        # All workers must have finished (no hung threads)
        self.assertFalse(any(w.is_alive() for w in workers))

        # Collect results
        results = [outcomes.get_nowait() for _ in range(worker_count)]
        allowed = sum(1 for r in results if r)
        rejected = worker_count - allowed

        # --- Proof B: Exact rate boundary ---
        self.assertEqual(allowed, limit, f"Expected exactly {limit} allowed, got {allowed}")
        self.assertEqual(rejected, worker_count - limit, f"Expected {worker_count - limit} rejected, got {rejected}")

        # --- Proof A: No lost updates — inspect the real Redis counter directly ---
        raw_value = self.redis.get(self.transformed_key)
        self.assertIsNotNone(raw_value, "Redis key must exist after concurrent writes")
        final_counter = int(raw_value)
        self.assertEqual(
            final_counter, worker_count,
            f"Expected Redis counter == {worker_count} (all increments accounted for), got {final_counter}. "
            "Lost updates detected!"
        )

        # --- Proof C: TTL exists and is positive ---
        ttl = self.redis.ttl(self.transformed_key)
        self.assertGreater(ttl, 0, f"TTL must be > 0, got {ttl}")

        # --- Proof D: Shared Redis state ---
        # If workers used separate keys or Python-side locks the counter could
        # still equal M by accident.  We additionally verify that no other keys
        # were created under our prefix during this test (proving a single
        # shared transformed key was the target).
        matching_keys = list(self.redis.scan_iter(f"barberos-atomic-test:*{self.logical_key}*"))
        self.assertEqual(len(matching_keys), 1, f"Expected exactly 1 Redis key, found {len(matching_keys)}")
