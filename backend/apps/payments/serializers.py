"""Serializers for payment APIs."""

from decimal import Decimal

from rest_framework import serializers

from apps.payments.models import Payment


class BookingHoldPaymentIntentSerializer(serializers.Serializer):
    """Read-only serializer for payment intent results created by hold."""

    payment_id = serializers.IntegerField(read_only=True)
    booking_hold_id = serializers.IntegerField(read_only=True)
    provider = serializers.CharField(read_only=True)
    provider_payment_id = serializers.CharField(allow_null=True, read_only=True)
    provider_client_secret = serializers.CharField(allow_null=True, read_only=True)
    amount = serializers.DecimalField(read_only=True, max_digits=12, decimal_places=2)
    currency = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)


class ManualPaymentRequestSerializer(serializers.Serializer):
    """Validate request body for manual/in-person payment recording."""

    booking_id = serializers.IntegerField(min_value=1)
    amount = serializers.DecimalField(min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    provider = serializers.ChoiceField(choices=[
        ("CASH", "CASH"),
        ("CARD_IN_PERSON", "CARD_IN_PERSON"),
        ("MANUAL", "MANUAL"),
    ])
    note = serializers.CharField(required=False, allow_blank=True, max_length=500)
    reference = serializers.CharField(required=False, allow_blank=True, max_length=255)


class PaymentAdminSerializer(serializers.ModelSerializer):
    """Read-only serializer for tenant-scoped payment admin display."""

    class Meta:
        model = Payment
        fields = [
            "id",
            "tenant_id",
            "customer_id",
            "context_type",
            "context_id",
            "payment_purpose",
            "provider",
            "provider_payment_id",
            "amount",
            "currency",
            "status",
            "metadata",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields
