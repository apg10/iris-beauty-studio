"""Cache configuration helpers with a production fail-closed policy."""

from django.core.exceptions import ImproperlyConfigured


def build_default_cache(*, debug: bool, backend: str, redis_url: str) -> dict:
    """Return the default cache configuration for the requested environment.

    Local memory is deliberately limited to debug/test environments. Production
    authentication throttles must share Redis state across all API workers.
    """
    normalized_backend = backend.strip().casefold()

    if normalized_backend in {"redis", "rediscache"}:
        if not redis_url:
            raise ImproperlyConfigured(
                "REDIS_URL is required when DJANGO_CACHE_BACKEND=redis."
            )
        return {
            "default": {
                "BACKEND": "django.core.cache.backends.redis.RedisCache",
                "LOCATION": redis_url,
                "KEY_PREFIX": "barberos",
            }
        }

    if debug and normalized_backend in {"", "locmem", "local"}:
        return {
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "barberos-local",
            }
        }

    raise ImproperlyConfigured(
        "Production requires DJANGO_CACHE_BACKEND=redis and a reachable REDIS_URL; "
        "LocMemCache is allowed only when DJANGO_DEBUG=true."
    )
