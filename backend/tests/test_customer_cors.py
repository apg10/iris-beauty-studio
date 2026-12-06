"""CORS contract tests for the local Expo Customer Web surface."""

from django.test import override_settings
from rest_framework.test import APITestCase


class CustomerWebCorsTests(APITestCase):
    endpoint = "/api/customer/shops/iris-beauty-studio/services/"
    allowed_origin = "http://localhost:8082"

    @override_settings(
        CORS_ALLOWED_ORIGINS=["http://localhost:8082", "http://127.0.0.1:8082"],
        CORS_URLS_REGEX=r"^/api/customer/shops/",
    )
    def test_allowed_origin_get_receives_exact_cors_header(self):
        response = self.client.get(self.endpoint, HTTP_ORIGIN=self.allowed_origin)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["Access-Control-Allow-Origin"], self.allowed_origin)
        self.assertNotIn("*", response["Access-Control-Allow-Origin"])

    @override_settings(
        CORS_ALLOWED_ORIGINS=["http://localhost:8082"],
        CORS_URLS_REGEX=r"^/api/customer/shops/",
    )
    def test_unlisted_origin_does_not_receive_cors_header(self):
        response = self.client.get(
            self.endpoint,
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(response.status_code, 404)
        self.assertNotIn("Access-Control-Allow-Origin", response)

    @override_settings(
        CORS_ALLOWED_ORIGINS=["http://localhost:8082"],
        CORS_URLS_REGEX=r"^/api/customer/shops/",
        CORS_ALLOW_CREDENTIALS=False,
    )
    def test_allowed_origin_preflight_allows_required_guest_headers(self):
        response = self.client.options(
            self.endpoint,
            HTTP_ORIGIN=self.allowed_origin,
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS=(
                "content-type,idempotency-key,authorization,x-booking-capability"
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Access-Control-Allow-Origin"], self.allowed_origin)
        self.assertNotIn("Access-Control-Allow-Credentials", response)
        allowed_headers = response["Access-Control-Allow-Headers"].lower()
        for header in (
            "content-type",
            "idempotency-key",
            "authorization",
            "x-booking-capability",
        ):
            self.assertIn(header, allowed_headers)
