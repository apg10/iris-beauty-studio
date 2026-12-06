"""Stripe webhook and payment APIs for admin actions."""

import json

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.exceptions import NotFound, ParseError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import has_active_membership, has_any_role
from apps.bookings.domain import (
    BookingNotFoundError,
    BookingStateError,
    BookingValidationError,
)
from apps.bookings.models import BookingHold
from apps.payments.domain import (
    PaymentProviderConfigurationError,
    create_booking_hold_payment_intent,
    record_manual_booking_payment,
)
from apps.payments.models import Payment

from .serializers import (
    BookingHoldPaymentIntentSerializer,
    ManualPaymentRequestSerializer,
    PaymentAdminSerializer,
)
from .webhook import (
    consume_webhook_event,
    is_webhook_secret_configured,
    parse_stripe_event,
    validate_webhook_signature,
)


class IsPaymentOperator(BasePermission):
    """Require authenticated active tenant membership and OWNER/MANAGER role."""

    def has_permission(self, request, view):
        return (
            bool(getattr(request.user, "is_authenticated", False))
            and getattr(request, "tenant", None) is not None
            and has_active_membership(getattr(request, "membership", None))
            and has_any_role(getattr(request, "membership", None), ("OWNER", "MANAGER"))
        )


class BookingHoldIntentViewSet(GenericViewSet):
    """Thin API that exposes create-intent for a booking hold."""

    permission_classes = [IsPaymentOperator]
    http_method_names = ["post", "head", "options"]
    lookup_field = "hold_id"

    def get_object(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            raise NotFound("Booking hold not found.")
        hold = BookingHold.objects.filter(
            pk=self.kwargs["hold_id"],
            tenant=tenant,
        ).first()
        return hold

    @action(detail=True, methods=["post"])
    def intent(self, request, hold_id=None):
        if has_any_role(getattr(request, "membership", None), ("BARBER",)):
            return Response(
                {"detail": "Barbers cannot create payment intents."},
                status=status.HTTP_403_FORBIDDEN,
            )

        target_tenant = getattr(request, "tenant", None)
        if target_tenant is None:
            return Response(
                {"detail": "Booking hold not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        hold = BookingHold.objects.filter(
            pk=hold_id,
            tenant=target_tenant,
        ).first()
        if hold is None:
            return Response(
                {"detail": "Booking hold was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            result = create_booking_hold_payment_intent(
                tenant=request.tenant,
                hold_id=hold.pk,
                provider=Payment.Provider.STRIPE,
                now=timezone.now(),
            )
        except PaymentProviderConfigurationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except BookingNotFoundError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_404_NOT_FOUND,
            )
        except BookingStateError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except BookingValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except DjangoValidationError as exc:
            reason = str(exc)
            if "cannot replace" in reason.lower():
                return Response(
                    {"detail": reason},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(
                {"detail": reason},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = BookingHoldPaymentIntentSerializer(result)
        response_status = status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
        return Response(serializer.data, status=response_status)


@api_view(["POST"])
def stripe_webhook(request):
    """Handle Stripe webhook events for idempotent Payment processing.

    Signature verification and `WebhookEvent` idempotency are enforced here.
    No tenant header or authentication is required — the endpoint must be callable
    by Stripe without user context.
    """
    raw_body = request.body
    signature_header: str | None = request.META.get("HTTP_STRIPE_SIGNATURE")

    if not is_webhook_secret_configured():
        return Response(
            {"detail": "Webhook signing secret is not configured."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if not validate_webhook_signature(raw_body, signature_header):
        return Response(
            {"detail": "Invalid signature."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        envelope = parse_stripe_event(raw_body)
    except json.JSONDecodeError:
        return Response(
            {"detail": "Invalid JSON payload."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Reject empty id (Stripe always includes an ``id`` field).
    if not envelope.id:
        return Response(
            {"detail": "Event missing provider event id."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    consume_webhook_event(
        provider_event_id=envelope.id,
        event_type=envelope.type,
        raw_payload=raw_body,
    )

    return Response(status=status.HTTP_200_OK)


class IsPaymentAdminListPermission(BasePermission):
    """Require authenticated active tenant membership and OWNER/MANAGER role for list/detail.

    BARBER is explicitly forbidden (read-only admin payments).
    """

    def has_permission(self, request, view):
        user = getattr(request.user, "is_authenticated", False)
        if not user:
            return False

        tenant = getattr(request, "tenant", None)
        membership = getattr(request, "membership", None)
        if tenant is None or not has_active_membership(membership):
            return False

        # BARBER is explicitly forbidden for payment admin access.
        if has_any_role(membership, ("BARBER",)):
            return False

        return has_any_role(membership, ("OWNER", "MANAGER"))


class PaymentAdminViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only tenant-scoped payment list and detail."""

    serializer_class = PaymentAdminSerializer
    permission_classes = [IsPaymentAdminListPermission]
    lookup_field = "pk"
    pagination_class = None

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return Payment.objects.none()
        qs = (
            Payment.objects.filter(tenant=tenant)
            .select_related("customer")
            .order_by("-created_at", "id")
        )
        # Optional lightweight filters.
        status_filter = self.request.query_params.get("status")
        if status_filter is not None:
            valid_statuses = {s[0] for s in Payment.Status.choices}
            if status_filter not in valid_statuses:
                raise ParseError(f"'{status_filter}' is not a valid payment status.")
            qs = qs.filter(status=status_filter)

        context_type = self.request.query_params.get("context_type")
        if context_type is not None:
            valid_ctx = {ct[0] for ct in Payment.ContextType.choices}
            if context_type not in valid_ctx:
                raise ParseError(f"'{context_type}' is not a valid context type.")
            qs = qs.filter(context_type=context_type)

        provider_filter = self.request.query_params.get("provider")
        if provider_filter is not None:
            valid_prov = {p[0] for p in Payment.Provider.choices}
            if provider_filter not in valid_prov:
                raise ParseError(f"'{provider_filter}' is not a valid provider.")
            qs = qs.filter(provider=provider_filter)

        return qs

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        # Cross-tenant guard on detail: if the retrieved payment's tenant does not
        # match the request tenant return a 404. The manager queryset already filters
        # by tenant, but this is a safety belt for edge cases.
        request_tenant = getattr(request, "tenant", None)
        if request_tenant is not None and instance.tenant_id != request_tenant.pk:
            raise NotFound("Payment not found.")
        serializer = self.get_serializer(instance)
        return Response(serializer.data)


class ManualPaymentViewSet(viewsets.GenericViewSet):
    """Thin API to record manual/in-person payments against tenant bookings."""

    permission_classes = [IsPaymentOperator]
    pagination_class = None

    def create(self, request):
        serializer = ManualPaymentRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        target_tenant = getattr(request, "tenant", None)
        if target_tenant is None:
            return Response(
                {"detail": "Booking was not found in this tenant scope."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            payment = record_manual_booking_payment(
                tenant=target_tenant,
                booking_id=validated["booking_id"],
                amount=validated["amount"],
                provider=validated["provider"],
                note=validated.get("note", ""),
                reference=validated.get("reference", ""),
            )
        except BookingNotFoundError as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND
            )
        except (BookingValidationError, BookingStateError) as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST
            )

        result = PaymentAdminSerializer(payment).data
        return Response(result, status=status.HTTP_201_CREATED)
