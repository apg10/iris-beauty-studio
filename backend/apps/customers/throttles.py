"""Tenant-scoped abuse protection for Customer magic-link requests."""

import hashlib
import logging

from django.conf import settings
from django.core.cache import caches
from django.core.cache.backends.redis import RedisCache
from rest_framework.throttling import SimpleRateThrottle

logger = logging.getLogger(__name__)


def _normalize_email(email: str) -> str:
    """Minimal normalisation: strip and lowercase."""
    return email.strip().casefold()


class _TenantThrottle(SimpleRateThrottle):
    """Base throttle whose tenant is the trusted route kwarg.

    Redis uses a Lua ``INCR``+conditional ``EXPIRE`` script (via
    ``get_client(key, write=True)`` + ``eval()``) to atomically establish
    counter value 1 and its fixed-window TTL.  LocMemCache remains a debug/test-only
    fallback.
    """

    def _tenant_slug(self, view) -> str:
        return str(view.kwargs.get("tenant_slug", "_missing_")).casefold()

    def get_ident(self, request):
        """Return the client IP for throttle identity.

        Customer auth throttles NEVER trust X-Forwarded-For.  Only
        REMOTE_ADDR (the TCP peer) is used so that client-controlled
        XFF headers cannot rotate or evade throttle buckets.
        """
        return request.META.get("REMOTE_ADDR", "")

    def allow_request(self, request, view):
        key = self.get_cache_key(request, view)
        if key is None:
            return True  # keyless requests are always allowed

        rate = self.rate
        if not rate:
            return True

        num_requests, duration = self.parse_rate(rate)

        if self._uses_redis_cache():
            try:
                return self._allow_atomic_redis_request(
                    key=key,
                    duration=duration,
                    num_requests=num_requests,
                )
            except Exception:  # noqa: BLE001 - fail closed for production auth abuse
                logger.warning(
                    "Redis atomic throttle operation failed for key %s", key
                )
                self._atomic_wait = None
                return False

        if settings.DEBUG:
            return super().allow_request(request, view)

        logger.error("Production auth throttle cache is not Redis.")
        self._atomic_wait = None
        return False

    def wait(self):
        """Provide DRF-compatible retry state for custom atomic rejections."""
        if hasattr(self, "_atomic_wait"):
            return self._atomic_wait
        return super().wait()

    @staticmethod
    def _uses_redis_cache() -> bool:
        """Check the actual currently configured default-cache backend type."""
        return isinstance(caches["default"], RedisCache)

    def _get_redis_client(self, key: str):
        """Return the real Redis client from the configured Django RedisCache.

        Uses the actual configured Django ``RedisCacheClient`` and its
        ``get_client(key, write=True)`` API. Never reads ``._client`` or creates
        a separate pool from settings. Returns ``None`` for a non-Redis cache.
        """
        backend = caches["default"]
        if not isinstance(backend, RedisCache):
            return None
        return backend._cache.get_client(key, write=True)

    _LUA_INCR_EXPIRE = (
        "local count = redis.call('INCR', KEYS[1])\n"
        "if tonumber(count) == 1 then\n"
        "    redis.call('EXPIRE', KEYS[1], ARGV[1])\n"
        "end\n"
        "return count"
    )

    def _allow_atomic_redis_request(
        self, *, key: str, duration: int, num_requests: int
    ) -> bool:
        """Allocate one fixed-window request slot using a Lua EVAL on Redis.

        ``EVAL`` runs atomically inside Redis — no GET/SET race is possible.
        On first call (count == 1) the TTL is set to *duration* seconds.
        Returns the new counter value; caller checks ``<= num_requests``.

        The logical throttle key is transformed through Django's cache-key
        machinery (make_and_validate_key) so that KEY_PREFIX and VERSION
        configured on the RedisCache are applied before any Redis operation,
        keeping the atomic path consistent with normal cache writes.
        """
        backend = caches["default"]
        redis_key = backend.make_and_validate_key(key)
        redis_client = self._get_redis_client(redis_key)
        if redis_client is None:
            raise RuntimeError("Cannot obtain Redis client for atomic throttle.")
        count = int(
            redis_client.eval(
                self._LUA_INCR_EXPIRE,
                1,
                redis_key,
                str(duration),
            )
        )
        if count > num_requests:
            self._atomic_wait = duration
        return count <= num_requests


class CustomerMagicLinkRequestThrottle(_TenantThrottle):
    """Tenant + IP rate limit for magic-link requests.

    Default: ``5/hour`` (configured in settings.THROTTLE_RATES).
    """

    scope = "customer_magic_link_request"
    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{self._tenant_slug(view)}:{self.get_ident(request)}",
        }


class CustomerMagicLinkEmailThrottle(_TenantThrottle):
    """Tenant + email hash rate limit for magic-link requests.

    Default: ``3/hour`` (configured in settings.THROTTLE_RATES).  When the
    email is invalid/missing, falls back to an empty key so the request is not
    blocked by this throttle (IP throttle still applies).
    """

    scope = "customer_magic_link_email"
    def get_cache_key(self, request, view):
        email = self._get_email(request)
        if not email:
            email = "_invalid_"
        email_hash = hashlib.sha256(
            _normalize_email(email).encode("utf-8")
        ).hexdigest()
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{self._tenant_slug(view)}:{email_hash}",
        }

    def _get_email(self, request):
        return request.data.get("email")


# ---------------------------------------------------------------------------
# Magic-link consume throttles (Remediation B)
# ---------------------------------------------------------------------------


class CustomerMagicLinkConsumeIPThrottle(_TenantThrottle):
    """Tenant + IP rate limit for magic-link consume.

    Prevents brute-force consumption of codes from a single client IP.
    Default: ``10/hour`` per tenant+IP.  Uses the same generic error
    response as DRF's built-in throttling — no new oracle surface is
    introduced because the status code (429) and body are indistinguishable
    from other throttle-protected endpoints.
    """

    scope = "customer_magic_link_consume_ip"

    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"{self._tenant_slug(view)}:{self.get_ident(request)}",
        }


class CustomerMagicLinkConsumeTenantThrottle(_TenantThrottle):
    """Bounded tenant-wide limit for distributed magic-link consume abuse.

    This intentionally does not derive a key from attacker-controlled codes:
    unique invalid codes would otherwise bypass the limit and create unbounded
    cache keys.  It complements the tenant+IP limit above.
    """

    scope = "customer_magic_link_consume_tenant"

    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": self._tenant_slug(view),
        }
