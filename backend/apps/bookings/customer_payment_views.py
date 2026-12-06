"""Customer-owned BookingHold payment-intent endpoint."""

from __future__ import annotations

from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.domain import (
    BookingNotFoundError,
    BookingStateError,
    BookingValidationError,
)
from apps.bookings.models import BookingHold
from apps.customers.authentication import CustomerBearerAuthentication
from apps.customers.identity import (
    CustomerProfileUnresolvedError,
    resolve_canonical_customer,
)
from apps.payments.domain import (
    BookingHoldQuoteUnavailableError,
    PaymentProviderConfigurationError,
    PaymentProviderRejectedError,
    PaymentProviderRetryableError,
    create_customer_booking_hold_payment_intent,
)
from apps.payments.models import Payment
from apps.tenants.models import Tenant


class _CustomerPaymentIntentResponseSerializer(serializers.Serializer):
    """Customer-safe subset of one PaymentIntentResult."""

    payment_id = serializers.IntegerField(read_only=True)
    booking_hold_id = serializers.IntegerField(read_only=True)
    provider = serializers.CharField(read_only=True)
    provider_client_secret = serializers.CharField(allow_null=True, read_only=True)
    amount = serializers.DecimalField(read_only=True, max_digits=12, decimal_places=2)
    currency = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)


class _CustomerPaymentStatusResponseSerializer(serializers.Serializer):
    """Read-only customer-safe status for a hold's linked Payment."""

    payment_id = serializers.IntegerField(read_only=True)
    booking_hold_id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    provider = serializers.CharField(read_only=True)
    amount = serializers.DecimalField(read_only=True, max_digits=12, decimal_places=2)
    currency = serializers.CharField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)


class CustomerBookingHoldPaymentIntentView(APIView):
    """Create or recover the authenticated customer's Stripe intent for one hold."""

    authentication_classes = [CustomerBearerAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request: Request, tenant_slug: str, hold_id) -> Response:
        try:
            tenant = Tenant.objects.get(slug__iexact=tenant_slug)
        except Tenant.DoesNotExist:
            return Response(
                {"code": "BOOKING_HOLD_NOT_FOUND", "detail": "Booking hold was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            customer = resolve_canonical_customer(
                identity_id=request.auth.identity.pk,
                tenant_id=tenant.pk,
            )
        except CustomerProfileUnresolvedError:
            return Response(
                {
                    "code": "CUSTOMER_PROFILE_UNRESOLVED",
                    "detail": "Customer profile could not be resolved. Please verify your identity.",
                },
                status=status.HTTP_409_CONFLICT,
            )

        raw_idempotency_key = request.headers.get("Idempotency-Key")
        if raw_idempotency_key is None:
            return Response(
                {"code": "MISSING_IDEMPOTENCY_KEY", "detail": "Idempotency-Key header is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        idempotency_key = raw_idempotency_key.strip()
        if not idempotency_key or len(idempotency_key) > 255:
            return Response(
                {"code": "INVALID_IDEMPOTENCY_KEY", "detail": "Idempotency-Key header is invalid."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = create_customer_booking_hold_payment_intent(
                tenant=tenant,
                customer=customer,
                hold_id=hold_id,
                idempotency_key=idempotency_key,
                provider=Payment.Provider.STRIPE,
                now=timezone.now(),
            )
        except BookingNotFoundError:
            return Response(
                {"code": "BOOKING_HOLD_NOT_FOUND", "detail": "Booking hold was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except BookingHoldQuoteUnavailableError:
            return Response(
                {"code": "QUOTE_UNAVAILABLE", "detail": "Booking hold quote is unavailable."},
                status=status.HTTP_409_CONFLICT,
            )
        except (BookingStateError, BookingValidationError, PaymentProviderRejectedError):
            return Response(
                {"code": "HOLD_UNAVAILABLE", "detail": "Booking hold cannot create a payment intent."},
                status=status.HTTP_409_CONFLICT,
            )
        except (PaymentProviderConfigurationError, PaymentProviderRetryableError):
            return Response(
                {"code": "PAYMENT_UNAVAILABLE", "detail": "Payment service is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        payload = _CustomerPaymentIntentResponseSerializer(result).data
        response_status = status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
        return Response(payload, status=response_status)


class CustomerBookingHoldPaymentStatusView(APIView):
    """Read the authenticated customer's safe Payment status for one hold."""

    authentication_classes = [CustomerBearerAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request: Request, tenant_slug: str, hold_id: int) -> Response:
        try:
            tenant = Tenant.objects.get(slug__iexact=tenant_slug)
        except Tenant.DoesNotExist:
            return Response(
                {"code": "BOOKING_HOLD_NOT_FOUND", "detail": "Booking hold was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            customer = resolve_canonical_customer(
                identity_id=request.auth.identity.pk,
                tenant_id=tenant.pk,
            )
        except CustomerProfileUnresolvedError:
            return Response(
                {
                    "code": "CUSTOMER_PROFILE_UNRESOLVED",
                    "detail": "Customer profile could not be resolved. Please verify your identity.",
                },
                status=status.HTTP_409_CONFLICT,
            )

        hold = (
            BookingHold.objects.select_related("payment")
            .filter(pk=hold_id, tenant=tenant, customer=customer)
            .first()
        )
        if hold is None:
            return Response(
                {"code": "BOOKING_HOLD_NOT_FOUND", "detail": "Booking hold was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if hold.payment_id is None:
            return Response(
                {"code": "PAYMENT_NOT_FOUND", "detail": "Payment was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        payload = _CustomerPaymentStatusResponseSerializer(
            {
                "payment_id": hold.payment.pk,
                "booking_hold_id": hold.pk,
                "status": hold.payment.status,
                "provider": hold.payment.provider,
                "amount": hold.payment.amount,
                "currency": hold.payment.currency,
                "expires_at": hold.expires_at,
            }
        ).data
        return Response(payload, status=status.HTTP_200_OK)
