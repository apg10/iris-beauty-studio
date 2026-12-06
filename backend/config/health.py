"""
Health and readiness views for BarberOS backend.

/healthz/ — liveness probe, never depends on DB or Redis.
/readyz/  — readiness probe, checks DB connectivity and Redis ping.
            Returns 503 if either DB or Redis is unavailable.
            Per PDF: both are required for a green /readyz response.
"""

from django.conf import settings
from django.db import connection
from django.http import JsonResponse


def healthz(request):
    """Simple liveness check — always returns 200."""
    return JsonResponse({"status": "ok"})


def readyz(request):
    """Readiness check against DB and Redis dependencies."""
    result = {
        "status": "ok",
        "checks": {},
    }

    # Check database connectivity.
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        result["checks"]["database"] = "ok"
    except Exception:  # noqa: BLE001
        result["checks"]["database"] = "error"
        result["status"] = "error"

    # Check Redis connectivity.
    try:
        import redis as redis_lib
        r = redis_lib.Redis.from_url(settings.REDIS_URL)
        r.ping()
        result["checks"]["redis"] = "ok"
    except Exception:  # noqa: BLE001
        result["checks"]["redis"] = "error"
        result["status"] = "error"

    return JsonResponse(result, status=503 if result["status"] == "error" else 200)
