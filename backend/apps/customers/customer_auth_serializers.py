"""Serializers for Customer magic-link auth endpoints."""

from django.core.validators import EmailValidator
from rest_framework import serializers


class MagicLinkRequestSerializer(serializers.Serializer):
    """Accepts an email address for magic-link issuance."""

    email = serializers.EmailField(
        required=True,
        validators=[EmailValidator()],
    )


class MagicLinkConsumeSerializer(serializers.Serializer):
    """Accepts the opaque magic-link code for consumption."""

    code = serializers.CharField(required=True, min_length=1)


class SessionProbeSerializer(serializers.Serializer):
    """Response shape for the session probe endpoint.  No PII exposed."""

    authenticated = serializers.BooleanField()
    session_token = serializers.CharField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)
