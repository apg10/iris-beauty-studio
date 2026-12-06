"""Tests for health/readiness endpoints."""
from unittest.mock import MagicMock, patch

from django.test import Client, override_settings


def _mock_successful_cursor(mock_cursor):
    cursor = MagicMock()
    mock_cursor.return_value.__enter__.return_value = cursor
    mock_cursor.return_value.__exit__.return_value = None
    return cursor


class TestHealthz:
    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_healthz_returns_200_ok(self):
        response = Client().get("/healthz/")

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


class TestReadyz:
    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_readyz_returns_200_when_db_and_redis_ok(self):
        with patch("config.health.connection.cursor") as mock_cursor, patch(
            "redis.Redis.from_url"
        ) as mock_from_url:
            cursor = _mock_successful_cursor(mock_cursor)
            redis_client = MagicMock()
            redis_client.ping.return_value = True
            mock_from_url.return_value = redis_client

            response = Client().get("/readyz/")

        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "checks": {"database": "ok", "redis": "ok"},
        }
        cursor.execute.assert_called_once_with("SELECT 1")
        redis_client.ping.assert_called_once_with()

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_readyz_returns_503_when_db_fails(self):
        with patch("config.health.connection.cursor") as mock_cursor, patch(
            "redis.Redis.from_url"
        ) as mock_from_url:
            mock_cursor.side_effect = Exception("db unavailable")
            redis_client = MagicMock()
            redis_client.ping.return_value = True
            mock_from_url.return_value = redis_client

            response = Client().get("/readyz/")

        assert response.status_code == 503
        assert response.json() == {
            "status": "error",
            "checks": {"database": "error", "redis": "ok"},
        }
        redis_client.ping.assert_called_once_with()

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_readyz_returns_503_when_redis_ping_fails(self):
        """When Redis is installed but ping fails → status='error', 503."""
        with patch("config.health.connection.cursor") as mock_cursor, patch(
            "redis.Redis.from_url"
        ) as mock_from_url:
            cursor = _mock_successful_cursor(mock_cursor)
            redis_client = MagicMock()
            redis_client.ping.side_effect = Exception("redis unavailable")
            mock_from_url.return_value = redis_client

            response = Client().get("/readyz/")

        assert response.status_code == 503
        assert response.json() == {
            "status": "error",
            "checks": {"database": "ok", "redis": "error"},
        }
        cursor.execute.assert_called_once_with("SELECT 1")

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_readyz_200_when_redis_not_installed(self):
        """When redis module doesn't exist (e.g. never installed), readiness still returns 503
        per spec: both DB and Redis required. DB ok but no Redis → 503."""
        with patch("config.health.connection.cursor") as mock_cursor:
            _mock_successful_cursor(mock_cursor)

            import builtins
            real_imp = builtins.__import__

            def my_import(name, *args, **kwargs):
                if "redis" in name.lower():
                    raise ImportError(f"No module named '{name}'")
                return real_imp(name, *args, **kwargs)

            builtins.__import__ = my_import
            try:
                response = Client().get("/readyz/")
            finally:
                builtins.__import__ = real_imp

        assert response.status_code == 503
        checks = response.json()["checks"]
        assert checks["database"] == "ok"
        assert checks["redis"] == "error"
