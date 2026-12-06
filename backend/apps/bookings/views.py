"""Minimal tenant-scoped booking operator API for TASK-018D."""

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from apps.accounts.permissions import has_active_membership, has_any_role
from apps.availability.models import BlockedTime, LocationClosure, StaffSchedule
from apps.bookings.domain import (
    BookingConflictError,
    BookingDomainError,
    BookingValidationError,
    confirm_booking_hold,
    create_booking_hold,
    release_booking_hold,
    transition_booking_status,
)
from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingPolicy,
    BookingService,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.services.models import Service, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location

from .serializers import BookingHoldSerializer


class IsBookingOperator(BasePermission):
    """Require authenticated active tenant membership and an operator role."""

    def has_permission(self, request, view):
        return (
            bool(getattr(request.user, "is_authenticated", False))
            and getattr(request, "tenant", None) is not None
            and has_active_membership(getattr(request, "membership", None))
            and has_any_role(getattr(request, "membership", None), ("OWNER", "MANAGER", "BARBER"))
        )


class DomainErrorResponseMixin:
    def _domain_error_response(self, error):
        if isinstance(error, BookingConflictError):
            return Response({"detail": str(error)}, status=status.HTTP_409_CONFLICT)
        if isinstance(error, BookingValidationError):
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"detail": str(error)}, status=status.HTTP_409_CONFLICT)


def _slot_is_available(*, tenant, location, staff_member, service, visible_start, visible_end):
    """Revalidate the selected visible interval against the backend schedule."""
    try:
        location_timezone = ZoneInfo(location.timezone)
    except ZoneInfoNotFoundError:
        return False
    local_date = visible_start.astimezone(location_timezone).date()
    schedules = (
        StaffSchedule.objects.filter(
            tenant=tenant,
            location=location,
            staff_member=staff_member,
            weekday=local_date.weekday(),
            is_active=True,
        )
        .prefetch_related("breaks")
    )
    from apps.bookings.slot_calculator import calculate_bookable_slots

    with timezone.override(location_timezone):
        for schedule in schedules:
            slots = calculate_bookable_slots(
                service_duration_minutes=service.duration_minutes,
                date=local_date,
                staff_schedule=schedule,
                location_closures_qs=LocationClosure.objects.filter(
                    tenant=tenant,
                    location=location,
                ),
                blocked_times_qs=BlockedTime.objects.filter(
                    tenant=tenant,
                    location=location,
                ),
                buffer_before=service.buffer_before_minutes,
                buffer_after=service.buffer_after_minutes,
                location_timezone=location_timezone,
            )
            if any(slot.start == visible_start and slot.end == visible_end for slot in slots):
                return True
    return False


class BookingHoldViewSet(
    DomainErrorResponseMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = BookingHoldSerializer
    permission_classes = [IsBookingOperator]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return BookingHold.objects.none()
        queryset = BookingHold.objects.filter(tenant=tenant).select_related(
            "location", "customer", "staff_member", "service", "booking"
        )
        if getattr(self.request, "role", None) == "BARBER":
            queryset = queryset.filter(staff_member__user=self.request.user)
        return queryset

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        service = serializer.validated_data["service"]
        policy = service.booking_policy or BookingPolicy.objects.filter(
            tenant=request.tenant,
            is_default=True,
        ).first()
        if policy is None:
            return Response({"detail": "An effective booking policy is required."}, status=status.HTTP_400_BAD_REQUEST)
        visible_start = serializer.validated_data["start_at"]
        visible_end = visible_start + timedelta(minutes=service.duration_minutes)
        try:
            hold = create_booking_hold(
                tenant=request.tenant,
                customer=serializer.validated_data.get("customer"),
                location=serializer.validated_data["location"],
                staff_member=serializer.validated_data["staff_member"],
                service=serializer.validated_data["service"],
                start_at=visible_start - timedelta(minutes=service.buffer_before_minutes),
                end_at=visible_start
                + timedelta(
                    minutes=service.duration_minutes + service.buffer_after_minutes
                ),
                expires_at=timezone.now() + timedelta(minutes=policy.payment_timeout_minutes),
                availability_validator=lambda: _slot_is_available(
                    tenant=request.tenant,
                    location=serializer.validated_data["location"],
                    staff_member=serializer.validated_data["staff_member"],
                    service=service,
                    visible_start=visible_start,
                    visible_end=visible_end,
                ),
            )
        except BookingDomainError as error:
            return self._domain_error_response(error)
        return Response(self.get_serializer(hold).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        hold = self.get_object()
        if request.role == "BARBER" and hold.staff_member.user_id != request.user.pk:
            return Response({"detail": "Barbers may only act for their own staff profile."}, status=status.HTTP_403_FORBIDDEN)
        try:
            released = release_booking_hold(hold_id=hold.pk, tenant_id=request.tenant)
        except BookingDomainError as error:
            return self._domain_error_response(error)
        return Response(self.get_serializer(released).data, status=status.HTTP_200_OK)


class BookingCreateSerializer(serializers.Serializer):
    """Client-controlled booking selection fields only."""

    location_id = serializers.PrimaryKeyRelatedField(
        source="location",
        queryset=Location.objects.none(),
    )
    customer_id = serializers.PrimaryKeyRelatedField(
        source="customer",
        queryset=Customer.objects.none(),
    )
    staff_member_id = serializers.PrimaryKeyRelatedField(
        source="staff_member",
        queryset=StaffMember.objects.none(),
    )
    service_id = serializers.PrimaryKeyRelatedField(
        source="service",
        queryset=Service.objects.none(),
    )
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tenant = self._tenant()
        if tenant is not None:
            self.fields["location_id"].queryset = tenant.locations.filter(is_active=True)
            self.fields["customer_id"].queryset = tenant.customers.all()
            self.fields["staff_member_id"].queryset = tenant.staff_members.filter(is_active=True)
            self.fields["service_id"].queryset = tenant.services.filter(is_active=True)

    def _tenant(self):
        return getattr(self.context.get("request"), "tenant", None)

    def validate(self, attrs):
        request = self.context.get("request")
        tenant = self._tenant()
        if tenant is None or request is None:
            raise serializers.ValidationError({"tenant": "Tenant context is required."})
        if timezone.is_naive(attrs["start_at"]) or timezone.is_naive(attrs["end_at"]):
            raise serializers.ValidationError({"detail": "Datetimes must include a timezone."})
        if attrs["end_at"] <= attrs["start_at"]:
            raise serializers.ValidationError({"end_at": "Must be after start_at."})
        service = attrs["service"]
        if attrs["end_at"] - attrs["start_at"] != timedelta(minutes=service.duration_minutes):
            raise serializers.ValidationError({"end_at": "Must match the service duration."})
        staff_member = attrs["staff_member"]
        location = attrs["location"]
        if not StaffLocation.objects.filter(
            staff_member=staff_member,
            location=location,
        ).exists():
            raise serializers.ValidationError(
                {"staff_member_id": "Staff member is not assigned to this location."}
            )
        if not ServiceStaff.objects.filter(service=service, staff_member=staff_member, is_active=True).exists():
            raise serializers.ValidationError({"staff_member_id": "Staff member is not eligible for this service."})
        if request.role == "BARBER" and staff_member.user_id != request.user.pk:
            raise serializers.ValidationError({"staff_member_id": "Barbers may only act for their own staff profile."})
        return attrs


class BookingReadSerializer(serializers.ModelSerializer):
    services = serializers.SerializerMethodField()
    payment_summary = serializers.SerializerMethodField()
    customer_display_name = serializers.SerializerMethodField()
    staff_display_name = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            "id", "tenant_id", "location_id", "customer_id", "staff_member_id",
            "status", "start_at", "end_at", "total_duration_minutes",
            "subtotal_amount", "deposit_required_amount", "deposit_paid_amount",
            "remaining_amount", "currency", "booking_policy_snapshot",
            "created_by_type", "created_by_user_id", "services", "payment_summary",
            "customer_display_name", "staff_display_name", "created_at", "updated_at",
        ]

    def get_staff_display_name(self, obj):
        name = getattr(obj.staff_member, "display_name", None) or ""
        if name.strip():
            return name.strip()
        return f"Staff #{obj.staff_member_id}"

    def get_customer_display_name(self, obj):
        customer = obj.customer
        name = " ".join(part for part in (customer.first_name, customer.last_name) if part).strip()
        return name or f"Customer #{obj.customer_id}"

    def get_services(self, obj):
        return [
            {
                "service_id": line.service_id,
                "service_name_snapshot": line.service_name_snapshot,
                "price_snapshot": str(line.price_snapshot),
                "duration_minutes_snapshot": line.duration_minutes_snapshot,
                "buffer_before_minutes_snapshot": line.buffer_before_minutes_snapshot,
                "buffer_after_minutes_snapshot": line.buffer_after_minutes_snapshot,
            }
            for line in obj.services.all()
        ]

    def get_payment_summary(self, obj):
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None) if request else None
        if tenant is None:
            return {
                "paid_amount": str(obj.deposit_paid_amount),
                "remaining_amount": str(obj.remaining_amount),
                "currency": obj.currency,
                "payment_status_summary": "UNPAID" if obj.remaining_amount > 0 else "PAID",
            }
        succeeded_payments = Payment.objects.filter(
            tenant=tenant,
            context_type=Payment.ContextType.BOOKING,
            context_id=obj.pk,
            status=Payment.Status.SUCCEEDED,
        )
        manual_paid_amount = succeeded_payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        paid_amount = obj.deposit_paid_amount + manual_paid_amount
        remaining = max(obj.remaining_amount, Decimal("0.00"))
        payment_status = "PAID" if remaining == 0 else "PARTIALLY_PAID" if paid_amount > 0 else "UNPAID"
        return {
            "paid_amount": f"{paid_amount:.2f}",
            "remaining_amount": f"{remaining:.2f}",
            "currency": obj.currency,
            "payment_status_summary": payment_status,
        }


class PaymentRequiredUnsupported(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Payment is required for this service and is not supported by this endpoint."


class BookingViewSet(DomainErrorResponseMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = [IsBookingOperator]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return Booking.objects.none()
        queryset = Booking.objects.filter(tenant=tenant).prefetch_related("services").select_related("customer", "staff_member")
        date_param = self.request.query_params.get("date")
        if date_param is not None:
            try:
                parsed_date = date.fromisoformat(date_param)
            except ValueError:
                raise serializers.ValidationError({"date": "Invalid date format. Use YYYY-MM-DD."})
            try:
                tz = ZoneInfo(tenant.timezone or "UTC")
            except (ValueError, ZoneInfoNotFoundError):
                tz = ZoneInfo("UTC")
            local_start = datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=tz)
            local_end = local_start + timedelta(days=1)
            queryset = queryset.filter(start_at__gte=local_start, start_at__lt=local_end)
        staff_param = self.request.query_params.get("staff_id")
        if staff_param is not None:
            try:
                staff_id_val = int(staff_param)
            except (ValueError, TypeError):
                raise serializers.ValidationError({"staff_id": "Must be a valid integer."})
            target = StaffMember.objects.filter(tenant=tenant, pk=staff_id_val).first()
            if target is not None:
                queryset = queryset.filter(staff_member__id=target.pk)
            else:
                return Booking.objects.none()
        status_param = self.request.query_params.get("status")
        if status_param is not None:
            valid_statuses = [s[0] for s in Booking.Status.choices]
            if status_param not in valid_statuses:
                raise serializers.ValidationError({"status": f"Invalid status: {status_param}."})
            queryset = queryset.filter(status=status_param)
        location_param = self.request.query_params.get("location_id")
        if location_param is not None:
            try:
                location_id_val = int(location_param)
            except (ValueError, TypeError):
                raise serializers.ValidationError({"location_id": "Must be a valid integer."})
            target_location = tenant.locations.filter(pk=location_id_val).first()
            if target_location is not None:
                queryset = queryset.filter(location_id=target_location.pk)
            else:
                return Booking.objects.none()
        customer_param = self.request.query_params.get("customer_id")
        if customer_param is not None:
            try:
                customer_id_val = int(customer_param)
            except (ValueError, TypeError):
                raise serializers.ValidationError({"customer_id": "Must be a valid integer."})
            target_customer = tenant.customers.filter(pk=customer_id_val).first()
            if target_customer is not None:
                queryset = queryset.filter(customer_id=target_customer.pk)
            else:
                return Booking.objects.none()
        if getattr(self.request, "role", None) == "BARBER":
            queryset = queryset.filter(staff_member__user=self.request.user)
        return queryset

    def get_serializer_class(self):
        return BookingCreateSerializer if self.action == "create" else BookingReadSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        service = data["service"]
        policy = service.booking_policy or BookingPolicy.objects.filter(
            tenant=request.tenant,
            is_default=True,
        ).first()
        if policy is None:
            return Response({"detail": "An effective booking policy is required."}, status=status.HTTP_400_BAD_REQUEST)
        deposit = self._deposit_amount(service.price, policy)
        if deposit > Decimal("0.00"):
            raise PaymentRequiredUnsupported()

        before = service.buffer_before_minutes
        after = service.buffer_after_minutes
        occupied_start = data["start_at"] - timedelta(minutes=before)
        occupied_end = data["end_at"] + timedelta(minutes=after)
        now = timezone.now()
        try:
            with transaction.atomic():
                hold = create_booking_hold(
                    tenant=request.tenant,
                    location=data["location"],
                    customer=data["customer"],
                    staff_member=data["staff_member"],
                    service=service,
                    start_at=occupied_start,
                    end_at=occupied_end,
                    expires_at=now + timedelta(minutes=policy.payment_timeout_minutes),
                    now=now,
                    availability_validator=lambda: _slot_is_available(
                        tenant=request.tenant,
                        location=data["location"],
                        staff_member=data["staff_member"],
                        service=service,
                        visible_start=data["start_at"],
                        visible_end=data["end_at"],
                    ),
                )
                booking = Booking.objects.create(
                    tenant=request.tenant,
                    location=data["location"],
                    customer=data["customer"],
                    staff_member=data["staff_member"],
                    status=Booking.Status.CONFIRMED,
                    start_at=data["start_at"],
                    end_at=data["end_at"],
                    total_duration_minutes=service.duration_minutes,
                    subtotal_amount=service.price,
                    deposit_required_amount=Decimal("0.00"),
                    deposit_paid_amount=Decimal("0.00"),
                    remaining_amount=service.price,
                    currency=service.currency,
                    booking_policy_snapshot=self._policy_snapshot(policy),
                    created_by_type=(
                        Booking.CreatedByType.BARBER
                        if request.role == "BARBER"
                        else Booking.CreatedByType.ADMIN
                    ),
                    created_by_user=request.user,
                )
                BookingService.objects.create(
                    booking=booking,
                    service=service,
                    service_name_snapshot=service.name,
                    price_snapshot=service.price,
                    duration_minutes_snapshot=service.duration_minutes,
                    buffer_before_minutes_snapshot=before,
                    buffer_after_minutes_snapshot=after,
                )
                BookingStatusHistory.objects.create(
                    booking=booking,
                    from_status=None,
                    to_status=Booking.Status.CONFIRMED,
                    changed_by_user=request.user,
                    reason="Confirmed without payment requirement.",
                )
                confirm_booking_hold(
                    hold_id=hold.pk,
                    tenant_id=request.tenant,
                    booking=booking,
                    now=now,
                )
        except BookingDomainError as error:
            return self._domain_error_response(error)
        return Response(BookingReadSerializer(booking).data, status=status.HTTP_201_CREATED)

    def _transition(self, request, *, to_status):
        booking = self.get_object()
        try:
            transitioned = transition_booking_status(
                booking_id=booking.pk,
                tenant_id=request.tenant,
                to_status=to_status,
                changed_by_user=request.user,
                reason=request.data.get("reason", "") if hasattr(request, "data") else "",
            )
        except BookingDomainError as error:
            return self._domain_error_response(error)
        return Response(BookingReadSerializer(transitioned).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._transition(request, to_status=Booking.Status.CANCELLED)

    @action(detail=True, methods=["post"], url_path="check-in")
    def check_in(self, request, pk=None):
        return self._transition(request, to_status=Booking.Status.CHECKED_IN)

    @action(detail=True, methods=["post"], url_path="start-service")
    def start_service(self, request, pk=None):
        return self._transition(request, to_status=Booking.Status.IN_SERVICE)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        return self._transition(request, to_status=Booking.Status.COMPLETED)

    @action(detail=True, methods=["post"], url_path="mark-no-show")
    def mark_no_show(self, request, pk=None):
        return self._transition(request, to_status=Booking.Status.NO_SHOW)

    @staticmethod
    def _deposit_amount(subtotal, policy):
        if policy.deposit_type == BookingPolicy.DepositType.NONE:
            return Decimal("0.00")
        if policy.deposit_type == BookingPolicy.DepositType.FULL:
            return subtotal
        if policy.deposit_type == BookingPolicy.DepositType.FIXED:
            return min(subtotal, policy.deposit_value)
        return min(subtotal, (subtotal * policy.deposit_value / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    @staticmethod
    def _policy_snapshot(policy):
        return {
            "name": policy.name,
            "deposit_type": policy.deposit_type,
            "deposit_value": str(policy.deposit_value),
            "cancellation_window_hours": policy.cancellation_window_hours,
            "allow_reschedule": policy.allow_reschedule,
            "reschedule_window_hours": policy.reschedule_window_hours,
            "payment_timeout_minutes": policy.payment_timeout_minutes,
            "late_cancel_action": policy.late_cancel_action,
            "late_cancel_fee_type": policy.late_cancel_fee_type,
            "late_cancel_fee_value": (
                str(policy.late_cancel_fee_value)
                if policy.late_cancel_fee_value is not None
                else None
            ),
            "no_show_action": policy.no_show_action,
            "no_show_fee_type": policy.no_show_fee_type,
            "no_show_fee_value": (
                str(policy.no_show_fee_value)
                if policy.no_show_fee_value is not None
                else None
            ),
            "is_default": policy.is_default,
        }
