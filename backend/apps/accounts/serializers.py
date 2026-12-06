"""Authentication serializers for BarberOS.

Minimal first-party auth — only email + password (no third-party, no JWT by default).
All validation errors return structured messages that the view converts to 401/400.
"""

from django.contrib.auth import authenticate
from rest_framework import serializers


class LoginSerializer(serializers.Serializer):
    """Request serializer for /api/auth/login/."""

    email = serializers.EmailField(write_only=True)
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        email = attrs.get("email")
        password = attrs.get("password")

        # Attempt Django's authenticate with the custom User model.
        user = authenticate(
            username=email,  # User uses email as USERNAME_FIELD.
            password=password,
        )

        if user is None:
            raise serializers.ValidationError({
                "email": "Invalid credentials.",
            })

        if not user.is_active:
            raise serializers.ValidationError({
                "email": "Account is inactive.",
            })

        # Only add the user to validated_data if everything passed.
        attrs["user"] = user
        return attrs


class LogoutSerializer(serializers.Serializer):
    """No input required for /api/auth/logout/ (session flush on POST)."""
