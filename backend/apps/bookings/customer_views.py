"""Customer-facing BookingHold endpoint (ADR-011).

POST /api/customer/shops/<tenant_slug>/booking-holds/
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.customer_serializers import (
    CustomerBookingHoldRequestSerializer,
    GuestBookingHoldRequestSerializer,
)
from apps.bookings.domain import (
    BookingConflictError,
    BookingDomainError,
    BookingNotFoundError,
    BookingStateError,
    BookingValidationError,
    create_booking_hold,
)
from apps.bookings.models import BookingHold
from apps.customers.authentication import CustomerBearerAuthentication
from apps.customers.identity import (
    CustomerProfileUnresolvedError,
    resolve_canonical_customer,
)
from apps.customers.models import Customer
from apps.payments.domain import (
    PaymentProviderConfigurationError,
    PaymentProviderRejectedError,
    PaymentProviderRetryableError,
    create_customer_booking_checkout_session,
)
from apps.payments.models import Payment, ReconciliationCase
from apps.services.customer_availability import is_customer_slot_bookable
from apps.tenants.models import Tenant, TenantStatus


class _CustomerBookingHoldResponseSerializer(serializers.Serializer):
    """Minimal customer-safe hold response."""

    hold_id = serializers.UUIDField()
    status = serializers.CharField()
    expires_at = serializers.DateTimeField()
    service_id = serializers.IntegerField()
    location_id = serializers.IntegerField()
    staff_member_id = serializers.IntegerField()
    currency = serializers.CharField()
    subtotal_amount = serializers.CharField()
    due_now_amount = serializers.CharField()
    remaining_amount = serializers.CharField()
    booking_policy_snapshot = serializers.JSONField()


class CustomerBookingHoldView(APIView):
    """Create a customer-facing booking hold.

    Authentication & tenant rules (ADR-011):
    - Requires ``CustomerBearerAuthentication`` + ``IsAuthenticated``.
    - Tenant is resolved from the URL ``tenant_slug`` kwarg; auth remains
      tenant-scoped because the Bearer authenticator cross-checks the session's
      identity tenant against this slug.
    """

    authentication_classes = [CustomerBearerAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request: Request, tenant_slug: str) -> Response:
        # -- 1. Resolve tenant from URL path ----------------------------------
        try:
            tenant = Tenant.objects.get(
                slug__iexact=tenant_slug,
                status=TenantStatus.ACTIVE,
            )
        except Tenant.DoesNotExist:
            return Response(
                {"detail": "Tenant not found."}, status=status.HTTP_404_NOT_FOUND
            )

        # -- 2. Resolve canonical customer from authenticated identity ---------
        identity = request.auth.identity
        try:
            canonical_customer = resolve_canonical_customer(
                identity_id=identity.pk,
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

        # -- 3. Validate request body ------------------------------------------
        serializer = CustomerBookingHoldRequestSerializer(
            data=request.data,
            context={"tenant": tenant},
        )
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        service = validated["service"]
        location = validated["location"]
        staff_member = validated["staff_member"]
        visible_start = validated["start_at"]
        # -- 4. Derive hold interval server-side -------------------------------
        hold_start = visible_start - timedelta(minutes=service.buffer_before_minutes)
        hold_end = visible_start + timedelta(
            minutes=service.duration_minutes + service.buffer_after_minutes
        )

        # -- 5. Revalidate slot via availability helper (passed to domain) -----
        def _availability_check() -> bool:
            return is_customer_slot_bookable(
                tenant=tenant,
                location=location,
                service=service,
                staff_member=staff_member,
                start_at=visible_start,
                now=timezone.now(),
            )

        # -- 6. Create hold (expires_at=None → derived from policy) ----------
        try:
            with transaction.atomic():
                hold = create_booking_hold(
                    tenant=tenant,
                    customer=canonical_customer,
                    location=location,
                    staff_member=staff_member,
                    service=service,
                    start_at=hold_start,
                    end_at=hold_end,
                    expires_at=None,
                    availability_validator=_availability_check,
                )
        except BookingConflictError:
            return Response(
                {"code": "SLOT_UNAVAILABLE", "detail": "Selected slot is no longer available."},
                status=status.HTTP_409_CONFLICT,
            )
        except BookingDomainError as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_409_CONFLICT
            )

        # -- 7. Return customer-safe, server-owned data ------------------------
        return Response(
            {
                "hold_id": str(hold.pk),
                "status": hold.status,
                "expires_at": hold.expires_at,
                "service_id": hold.service_id,
                "location_id": hold.location_id,
                "staff_member_id": hold.staff_member_id,
                "currency": hold.currency or "",
                "subtotal_amount": str(hold.subtotal_amount or "0.00"),
                "due_now_amount": str(hold.due_now_amount or "0.00"),
                "remaining_amount": str(hold.remaining_amount or "0.00"),
                "booking_policy_snapshot": hold.booking_policy_snapshot or {},
            },
            status=status.HTTP_201_CREATED,
        )


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _capability_from_request(request: Request) -> str | None:
    value = request.headers.get("X-Booking-Capability")
    if value:
        return value.strip()
    return None


def _customer_principal(request: Request, tenant: Tenant):
    auth = getattr(request, "auth", None)
    identity = getattr(auth, "identity", None)
    if identity is None or identity.tenant_id != tenant.pk:
        return None
    try:
        return resolve_canonical_customer(identity_id=identity.pk, tenant_id=tenant.pk)
    except CustomerProfileUnresolvedError:
        return None


def _owned_hold(*, request: Request, tenant: Tenant, hold_id: int):
    hold = (
        BookingHold.objects.filter(pk=hold_id, tenant=tenant)
        .select_related("customer", "payment")
        .first()
    )
    if hold is None:
        return None
    principal = _customer_principal(request, tenant)
    if principal is not None and hold.customer_id == principal.pk:
        return hold
    capability = _capability_from_request(request)
    if capability and hold.guest_token_hash == _token_hash(capability):
        return hold
    return None


def _hold_response(hold: BookingHold, *, raw_token: str | None = None) -> dict:
    response = {
        "hold_id": hold.pk,
        "status": hold.status,
        "expires_at": hold.expires_at,
        "service_id": hold.service_id,
        "location_id": hold.location_id,
        "staff_member_id": hold.staff_member_id,
        "currency": hold.currency or "",
        "subtotal_amount": str(hold.subtotal_amount or "0.00"),
        "due_now_amount": str(hold.due_now_amount or "0.00"),
        "remaining_amount": str(hold.remaining_amount or "0.00"),
        "booking_policy_snapshot": hold.booking_policy_snapshot or {},
    }
    if raw_token is not None:
        response["guest_token"] = raw_token
    return response


def _same_guest_hold_request(*, hold: BookingHold, service, location, staff_member, start_at, customer_data) -> bool:
    """Compare a replay against the durable request identity, not live pricing."""
    buffer_before = (
        hold.buffer_before_minutes_snapshot
        if hold.buffer_before_minutes_snapshot is not None
        else service.buffer_before_minutes
    )
    return (
        hold.tenant_id == service.tenant_id
        and hold.service_id == service.pk
        and hold.location_id == location.pk
        and hold.staff_member_id == staff_member.pk
        and hold.start_at == start_at - timedelta(minutes=buffer_before)
        and all(getattr(hold.customer, field, "").strip() == value for field, value in customer_data.items())
    )


class GuestBookingHoldView(APIView):
    """Anonymous, slug-scoped hold creation with durable idempotency."""

    # Guest capability authorization is deliberately separate from Customer
    # Bearer authentication. Authorization headers are ignored on this public
    # route; checkout/status accept only X-Booking-Capability for guests.
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request: Request, tenant_slug: str) -> Response:
        try:
            tenant = Tenant.objects.get(
                slug__iexact=tenant_slug,
                status=TenantStatus.ACTIVE,
            )
        except Tenant.DoesNotExist:
            return Response({"detail": "Tenant not found."}, status=status.HTTP_404_NOT_FOUND)

        serializer = GuestBookingHoldRequestSerializer(data=request.data, context={"tenant": tenant})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        idempotency_key = (
            request.headers.get("Idempotency-Key") or data.get("idempotency_key") or ""
        ).strip()
        if not idempotency_key:
            return Response({"detail": "Idempotency-Key is required."}, status=status.HTTP_400_BAD_REQUEST)

        customer_data = {
            field: str(data.get(field, "") or "").strip()
            for field in ("first_name", "last_name", "email", "phone")
        }
        existing = BookingHold.objects.filter(idempotency_key=idempotency_key).select_related("customer").first()
        if existing is not None:
            same_request = _same_guest_hold_request(
                hold=existing,
                service=data["service"],
                location=data["location"],
                staff_member=data["staff_member"],
                start_at=data["start_at"],
                customer_data=customer_data,
            )
            if not same_request:
                return Response(
                    {"detail": "Idempotency key was already used for a different request."},
                    status=status.HTTP_409_CONFLICT,
                )
            # The raw capability is deliberately omitted on replay.
            return Response(_hold_response(existing), status=status.HTTP_200_OK)

        service = data["service"]
        location = data["location"]
        staff_member = data["staff_member"]
        visible_start = data["start_at"]
        hold_start = visible_start - timedelta(minutes=service.buffer_before_minutes)
        hold_end = visible_start + timedelta(minutes=service.duration_minutes + service.buffer_after_minutes)
        policy = service.booking_policy or tenant.booking_policies.filter(is_default=True).first()
        if policy is None:
            return Response({"detail": "An effective booking policy is required."}, status=status.HTTP_400_BAD_REQUEST)
        raw_token = secrets.token_urlsafe(32)
        now = timezone.now()

        def availability_check() -> bool:
            return is_customer_slot_bookable(
                tenant=tenant,
                location=location,
                service=service,
                staff_member=staff_member,
                start_at=visible_start,
                now=timezone.now(),
            )

        try:
            with transaction.atomic():
                customer = Customer.objects.create(tenant=tenant, **customer_data)
                hold = create_booking_hold(
                    tenant=tenant,
                    customer=customer,
                    location=location,
                    staff_member=staff_member,
                    service=service,
                    start_at=hold_start,
                    end_at=hold_end,
                    # Leave a small safety margin above Stripe's 30-minute
                    # minimum so checkout creation cannot cross that boundary
                    # between hold creation and the provider call.
                    expires_at=now + timedelta(minutes=max(31, policy.payment_timeout_minutes)),
                    now=now,
                    availability_validator=availability_check,
                )
                hold.idempotency_key = idempotency_key
                hold.guest_token_hash = _token_hash(raw_token)
                hold.save(update_fields=["idempotency_key", "guest_token_hash"])
        except BookingConflictError:
            return Response(
                {"code": "SLOT_UNAVAILABLE", "detail": "Selected slot is no longer available."},
                status=status.HTTP_409_CONFLICT,
            )
        except BookingDomainError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except IntegrityError:
            # Two identical first attempts can both pass the pre-check.  The
            # unique idempotency constraint elects one winner; reconcile the
            # losing request with that committed hold instead of returning 500.
            existing = (
                BookingHold.objects.filter(idempotency_key=idempotency_key)
                .select_related("customer")
                .first()
            )
            if existing is None:
                raise
            if not _same_guest_hold_request(
                hold=existing,
                service=data["service"],
                location=data["location"],
                staff_member=data["staff_member"],
                start_at=data["start_at"],
                customer_data=customer_data,
            ):
                return Response(
                    {"detail": "Idempotency key was already used for a different request."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(_hold_response(existing), status=status.HTTP_200_OK)

        return Response(_hold_response(hold, raw_token=raw_token), status=status.HTTP_201_CREATED)


class CustomerBookingCheckoutView(APIView):
    """Create a hosted Stripe Checkout Session for an owned hold."""

    authentication_classes = [CustomerBearerAuthentication]
    permission_classes = [AllowAny]

    def post(self, request: Request, tenant_slug: str, hold_id: int) -> Response:
        try:
            tenant = Tenant.objects.get(
                slug__iexact=tenant_slug,
                status=TenantStatus.ACTIVE,
            )
        except Tenant.DoesNotExist:
            return Response({"detail": "Tenant not found."}, status=status.HTTP_404_NOT_FOUND)
        hold = _owned_hold(request=request, tenant=tenant, hold_id=hold_id)
        if hold is None:
            return Response({"detail": "Booking hold was not found."}, status=status.HTTP_404_NOT_FOUND)
        idempotency_key = (
            request.headers.get("Idempotency-Key") or request.data.get("idempotency_key") or ""
        ).strip()
        if not idempotency_key:
            return Response({"detail": "Idempotency-Key is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = create_customer_booking_checkout_session(
                tenant=tenant,
                customer=hold.customer,
                hold_id=hold.pk,
                idempotency_key=idempotency_key,
                provider=Payment.Provider.STRIPE,
            )
        except (PaymentProviderConfigurationError, PaymentProviderRetryableError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except (PaymentProviderRejectedError, BookingValidationError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (BookingNotFoundError, BookingStateError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(
            {
                "hold_id": result.booking_hold_id,
                "payment_id": result.payment_id,
                "checkout_session_id": result.checkout_session_id,
                "checkout_url": result.checkout_url,
                "amount": str(result.amount),
                "currency": result.currency,
                "status": result.status,
            },
            status=status.HTTP_200_OK if not result.created else status.HTTP_201_CREATED,
        )


class CustomerBookingStatusView(APIView):
    """Minimal ownership-protected hold status endpoint."""

    authentication_classes = [CustomerBearerAuthentication]
    permission_classes = [AllowAny]

    def get(self, request: Request, tenant_slug: str, hold_id: int) -> Response:
        try:
            tenant = Tenant.objects.get(
                slug__iexact=tenant_slug,
                status=TenantStatus.ACTIVE,
            )
        except Tenant.DoesNotExist:
            return Response({"detail": "Tenant not found."}, status=status.HTTP_404_NOT_FOUND)
        hold = _owned_hold(request=request, tenant=tenant, hold_id=hold_id)
        if hold is None:
            return Response({"detail": "Booking hold was not found."}, status=status.HTTP_404_NOT_FOUND)
        if hold.status == BookingHold.Status.ACTIVE and hold.expires_at <= timezone.now():
            # Re-read under lock before expiring.  A webhook that confirms the
            # hold first must win; never save a stale ACTIVE object over it.
            with transaction.atomic():
                locked_hold = (
                    BookingHold.objects.select_for_update()
                    .select_related("payment")
                    .get(pk=hold.pk, tenant=tenant)
                )
                if (
                    locked_hold.status == BookingHold.Status.ACTIVE
                    and locked_hold.expires_at <= timezone.now()
                ):
                    locked_hold.status = BookingHold.Status.EXPIRED
                    locked_hold.save(update_fields=["status"])
                hold = locked_hold

        # Fetch reconciliation case if applicable.
        reconciliation = None
        if hold.payment_id and hold.payment.status == Payment.Status.SUCCEEDED and hold.status in (
            BookingHold.Status.EXPIRED,
            BookingHold.Status.RELEASED,
        ):
            active_case = (
                ReconciliationCase.objects.filter(
                    payment_id=hold.payment_id,
                    status__in=[
                        ReconciliationCase.Status.PENDING,
                        ReconciliationCase.Status.REFUND_INITIATED,
                        ReconciliationCase.Status.REFUND_FAILED,
                        ReconciliationCase.Status.MANUAL_REVIEW,
                    ],
                )
                .order_by("-created_at")
                .first()
            )
            if active_case:
                reconciliation = {
                    "case_id": active_case.pk,
                    "status": active_case.status,
                    "decision": active_case.decision,
                }

        return Response(
            {
                "hold_id": hold.pk,
                "status": hold.status,
                "expires_at": hold.expires_at,
                "payment_status": hold.payment.status if hold.payment_id else None,
                "booking_id": hold.booking_id,
                "currency": hold.currency or "",
                "subtotal_amount": str(hold.subtotal_amount or "0.00"),
                "due_now_amount": str(hold.due_now_amount or "0.00"),
                "remaining_amount": str(hold.remaining_amount or "0.00"),
                "reconciliation": reconciliation,
            }
        )
