"""Focused tests for Stripe webhook payment status processing."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingService,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.payments.models import Payment, WebhookEvent
from apps.payments.webhook import validate_webhook_signature
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant

WEBHOOK_SECRET = "whsec_test_webhook"


def _raw_event(
    *,
    event_id: str,
    event_type: str,
    payment_intent_id: str,
    metadata: dict[str, str] | None = None,
) -> bytes:
    return json.dumps(
        {
            "id": event_id,
            "object": "event",
            "type": event_type,
            "data": {
                "object": {
                    "id": payment_intent_id,
                    "object": "payment_intent",
                    **({"metadata": metadata} if metadata is not None else {}),
                }
            },
        },
        separators=(",", ":"),
    ).encode("utf-8")


def _signature(raw_body: bytes, *, secret: str = WEBHOOK_SECRET, timestamp: str = "1700000000") -> str:
    signed_payload = timestamp.encode("utf-8") + b"." + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


class StripeWebhookSignatureTest(TestCase):
    def test_validates_stripe_style_signature_against_raw_body(self):
        raw_body = _raw_event(
            event_id="evt_sig_valid",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_sig_valid",
        )

        with override_settings(STRIPE_WEBHOOK_SECRET=WEBHOOK_SECRET):
            self.assertTrue(validate_webhook_signature(raw_body, _signature(raw_body)))

    def test_rejects_invalid_signature(self):
        raw_body = _raw_event(
            event_id="evt_sig_invalid",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_sig_invalid",
        )

        with override_settings(STRIPE_WEBHOOK_SECRET=WEBHOOK_SECRET):
            self.assertFalse(validate_webhook_signature(raw_body, "t=1700000000,v1=bad"))

    def test_rejects_when_secret_is_not_configured(self):
        raw_body = _raw_event(
            event_id="evt_no_secret",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_no_secret",
        )

        with override_settings(STRIPE_WEBHOOK_SECRET=""):
            self.assertFalse(validate_webhook_signature(raw_body, _signature(raw_body)))


@override_settings(STRIPE_WEBHOOK_SECRET=WEBHOOK_SECRET, ALLOWED_HOSTS=["testserver"])
class StripeWebhookAPITest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="Webhook Shop", slug="webhook-shop", legal_name="Webhook LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="Pay")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Webhook Staff", is_bookable=True)
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Webhook Cut",
            price=Decimal("40.00"),
            duration_minutes=45,
        )
        now = datetime.now(tz=UTC)
        self.hold = BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=now + timedelta(hours=2),
            end_at=now + timedelta(hours=3),
            expires_at=now + timedelta(minutes=30),
            status=BookingHold.Status.ACTIVE,
        )
        self.payment = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=self.hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            provider_payment_id="pi_webhook_123",
            provider_client_secret="cs_webhook_123",
            amount=Decimal("10.00"),
            currency="USD",
            status=Payment.Status.PROCESSING,
        )
        self.hold.payment = self.payment
        self.hold.save(update_fields=["payment"])

    def post_event(self, raw_body: bytes, signature: str | None = None):
        return self.client.post(
            "/api/webhook/stripe/",
            data=raw_body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=signature or _signature(raw_body),
        )

    def test_valid_succeeded_event_confirms_eligible_linked_booking_hold(self):
        raw_body = _raw_event(
            event_id="evt_success",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_success")
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        self.assertIsNotNone(event.processed_at)
        self.hold.refresh_from_db()
        self.assertEqual(self.hold.status, BookingHold.Status.CONFIRMED)
        self.assertIsNotNone(self.hold.booking_id)
        booking = Booking.objects.filter(tenant=self.tenant).first()
        self.assertIsNotNone(booking)
        self.assertEqual(booking.services.count(), 1)
        self.assertEqual(BookingStatusHistory.objects.filter(booking=booking).count(), 1)

    def test_duplicate_provider_event_id_is_idempotent(self):
        raw_body = _raw_event(
            event_id="evt_duplicate",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        first = self.post_event(raw_body)
        second = self.post_event(raw_body)

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(WebhookEvent.objects.filter(provider_event_id="evt_duplicate").count(), 1)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(self.hold.status, BookingHold.Status.CONFIRMED)
        self.assertEqual(Booking.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(BookingService.objects.filter(booking__tenant=self.tenant).count(), 1)
        self.assertEqual(BookingStatusHistory.objects.filter(booking__tenant=self.tenant).count(), 1)

    def test_invalid_signature_returns_400_without_webhook_event(self):
        raw_body = _raw_event(
            event_id="evt_bad_sig",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body, signature="t=1700000000,v1=bad")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(WebhookEvent.objects.filter(provider_event_id="evt_bad_sig").exists())
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PROCESSING)

    def test_malformed_json_returns_400_without_webhook_event(self):
        raw_body = b'{"id":"evt_bad_json",'

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WebhookEvent.objects.count(), 0)

    def test_missing_provider_event_id_returns_400_without_webhook_event(self):
        raw_body = json.dumps(
            {
                "type": "payment_intent.succeeded",
                "data": {"object": {"id": self.payment.provider_payment_id}},
            },
            separators=(",", ":"),
        ).encode("utf-8")

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WebhookEvent.objects.count(), 0)

    def test_missing_payment_creates_failed_webhook_event_without_side_effects(self):
        raw_body = _raw_event(
            event_id="evt_missing_payment",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_missing_payment",
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        event = WebhookEvent.objects.get(provider_event_id="evt_missing_payment")
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        self.assertIn("No Payment found", event.error_message)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PROCESSING)
        self.assertEqual(Booking.objects.count(), 0)

    def test_verified_metadata_binds_unbound_current_payment_then_confirms_hold(self):
        self.payment.provider_payment_id = None
        self.payment.provider_client_secret = None
        self.payment.status = Payment.Status.PENDING
        self.payment.save(update_fields=["provider_payment_id", "provider_client_secret", "status"])

        raw_body = _raw_event(
            event_id="evt_metadata_bind",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_metadata_bind",
            metadata={
                "payment_id": str(self.payment.pk),
                "tenant_id": str(self.tenant.pk),
                "booking_hold_id": str(self.hold.pk),
                "customer_id": str(self.customer.pk),
            },
        )
        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_metadata_bind")
        self.assertEqual(self.payment.provider_payment_id, "pi_metadata_bind")
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        self.assertEqual(self.hold.status, BookingHold.Status.CONFIRMED)

    def test_metadata_mismatch_or_existing_binding_has_no_payment_side_effect(self):
        self.payment.provider_payment_id = None
        self.payment.provider_client_secret = None
        self.payment.status = Payment.Status.PENDING
        self.payment.save(update_fields=["provider_payment_id", "provider_client_secret", "status"])

        base_metadata = {
            "payment_id": str(self.payment.pk),
            "tenant_id": str(self.tenant.pk),
            "booking_hold_id": str(self.hold.pk),
            "customer_id": str(self.customer.pk),
        }
        cases = {
            "wrong_tenant": {**base_metadata, "tenant_id": str(self.tenant.pk + 1)},
            "wrong_customer": {**base_metadata, "customer_id": str(self.customer.pk + 1)},
            "malformed_payment": {**base_metadata, "payment_id": "not-an-id"},
        }
        for label, metadata in cases.items():
            with self.subTest(label=label):
                raw_body = _raw_event(
                    event_id=f"evt_metadata_{label}",
                    event_type="payment_intent.succeeded",
                    payment_intent_id=f"pi_metadata_{label}",
                    metadata=metadata,
                )
                response = self.post_event(raw_body)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                event = WebhookEvent.objects.get(provider_event_id=f"evt_metadata_{label}")
                self.assertEqual(event.status, WebhookEvent.Status.FAILED)
                self.payment.refresh_from_db()
                self.assertIsNone(self.payment.provider_payment_id)
                self.assertEqual(self.payment.status, Payment.Status.PENDING)

        self.payment.provider_payment_id = "pi_already_bound"
        self.payment.save(update_fields=["provider_payment_id"])
        raw_body = _raw_event(
            event_id="evt_metadata_rebind",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_metadata_rebind",
            metadata=base_metadata,
        )
        response = self.post_event(raw_body)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_metadata_rebind")
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        self.assertEqual(self.payment.provider_payment_id, "pi_already_bound")
        self.assertEqual(self.payment.status, Payment.Status.PENDING)

    def test_unsupported_event_creates_failed_webhook_event_without_payment_change(self):
        raw_body = _raw_event(
            event_id="evt_unsupported",
            event_type="payment_intent.requires_action",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        event = WebhookEvent.objects.get(provider_event_id="evt_unsupported")
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        self.assertIn("Unsupported event type", event.error_message)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PROCESSING)

    def test_payment_failed_event_updates_processing_payment_to_failed(self):
        raw_body = _raw_event(
            event_id="evt_failed",
            event_type="payment_intent.payment_failed",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.hold.refresh_from_db()
        self.assertEqual(self.hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(Booking.objects.count(), 0)

    def test_late_success_for_replaced_failed_payment_cannot_confirm_or_relink_hold(self):
        """A terminal old Payment remains auditable after a replacement is linked."""
        self.payment.status = Payment.Status.FAILED
        self.payment.save(update_fields=["status"])
        replacement = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=self.hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            provider_payment_id="pi_webhook_replacement",
            provider_client_secret="cs_webhook_replacement",
            amount=Decimal("10.00"),
            currency="USD",
            status=Payment.Status.PROCESSING,
        )
        self.hold.payment = replacement
        self.hold.save(update_fields=["payment"])

        raw_body = _raw_event(
            event_id="evt_late_success_for_failed_payment",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )
        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_late_success_for_failed_payment")
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        self.assertEqual(self.hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(self.hold.payment_id, replacement.pk)
        self.assertFalse(Booking.objects.filter(tenant=self.tenant).exists())

    def test_payment_canceled_event_does_not_confirm_booking(self):
        raw_body = _raw_event(
            event_id="evt_canceled",
            event_type="payment_intent.canceled",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.CANCELLED)
        self.assertEqual(self.hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(Booking.objects.count(), 0)

    def test_payment_processing_event_does_not_confirm_booking(self):
        self.payment.status = Payment.Status.PENDING
        self.payment.save(update_fields=["status"])
        raw_body = _raw_event(
            event_id="evt_processing",
            event_type="payment_intent.processing",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PROCESSING)
        self.assertEqual(self.hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(Booking.objects.count(), 0)

    def test_succeeded_order_payment_does_not_create_booking(self):
        order_payment = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.ORDER,
            context_id=99999,
            payment_purpose=Payment.Purpose.ORDER_PAYMENT,
            provider=Payment.Provider.STRIPE,
            provider_payment_id="pi_order_webhook",
            amount=Decimal("10.00"),
            currency="USD",
            status=Payment.Status.PROCESSING,
        )
        raw_body = _raw_event(
            event_id="evt_order_success",
            event_type="payment_intent.succeeded",
            payment_intent_id=order_payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        order_payment.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_order_success")
        self.assertEqual(order_payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        self.assertEqual(Booking.objects.count(), 0)
        self.hold.refresh_from_db()
        self.assertEqual(self.hold.status, BookingHold.Status.ACTIVE)

    def test_confirmation_failure_after_succeeded_records_failed_webhook_event(self):
        self.hold.status = BookingHold.Status.RELEASED
        self.hold.save(update_fields=["status"])
        raw_body = _raw_event(
            event_id="evt_confirm_fail",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_confirm_fail")
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(self.hold.status, BookingHold.Status.RELEASED)
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        msg = event.error_message
        self.assertIn("Booking confirmation after payment SUCCEEDED failed", msg)
        self.assertIn(f"payment_id={self.payment.pk}", msg)
        self.assertIn("context_type=BOOKING", msg)
        self.assertIn(f"context_id={self.hold.pk}", msg)
        self.assertIn("BookingStateError", msg)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingService.objects.count(), 0)
        self.assertEqual(BookingStatusHistory.objects.count(), 0)

    def test_confirmation_failure_on_released_hold_has_audit_fields(self):
        """Released hold -> Payment SUCCEEDED, WebhookEvent FAILED with full audit fields."""
        self.hold.status = BookingHold.Status.RELEASED
        self.hold.save(update_fields=["status"])
        raw_body = _raw_event(
            event_id="evt_released_hold",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        hold = BookingHold.objects.get(pk=self.hold.pk)
        event = WebhookEvent.objects.get(provider_event_id="evt_released_hold")
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(hold.status, BookingHold.Status.RELEASED)
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        msg = event.error_message
        self.assertIn("Booking confirmation after payment SUCCEEDED failed", msg)
        self.assertIn(f"payment_id={self.payment.pk}", msg)
        self.assertIn("context_type=BOOKING", msg)
        self.assertIn(f"context_id={hold.pk}", msg)
        self.assertIn("BookingStateError", msg)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingService.objects.count(), 0)
        self.assertEqual(BookingStatusHistory.objects.count(), 0)

    def test_confirmation_failure_on_expired_hold_sets_expired_and_has_audit_fields(self):
        """Expired hold -> hold becomes EXPIRED, Payment SUCCEEDED, WebhookEvent FAILED with audit fields."""
        self.hold.expires_at = datetime.now(tz=UTC) - timedelta(minutes=1)
        self.hold.save(update_fields=["expires_at"])
        raw_body = _raw_event(
            event_id="evt_expired_hold",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        hold = BookingHold.objects.get(pk=self.hold.pk)
        event = WebhookEvent.objects.get(provider_event_id="evt_expired_hold")
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(hold.status, BookingHold.Status.EXPIRED)
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        msg = event.error_message
        self.assertIn("Booking confirmation after payment SUCCEEDED failed", msg)
        self.assertIn(f"payment_id={self.payment.pk}", msg)
        self.assertIn("context_type=BOOKING", msg)
        self.assertIn(f"context_id={hold.pk}", msg)
        self.assertIn("BookingStateError", msg)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingService.objects.count(), 0)
        self.assertEqual(BookingStatusHistory.objects.count(), 0)

    def test_confirmation_failure_on_conflict_after_payment_records_booking_conflict_error(self):
        """Active conflicting hold created -> Payment SUCCEEDED, WebhookEvent FAILED with BookingConflictError."""
        # Create another ACTIVE hold in a non-overlapping slot to avoid the initial conflict check on setup
        now = datetime.now(tz=UTC)
        self.hold.start_at = now + timedelta(hours=5)
        self.hold.end_at = now + timedelta(hours=6)
        self.hold.expires_at = now + timedelta(minutes=30)
        self.hold.save(update_fields=["start_at", "end_at", "expires_at"])

        # Create a conflicting hold that overlaps the time slot we'll confirm to
        BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
            service=self.service,
            start_at=now + timedelta(hours=5, minutes=10),
            end_at=now + timedelta(hours=6, minutes=30),
            expires_at=now + timedelta(minutes=30),
            status=BookingHold.Status.ACTIVE,
        )

        raw_body = _raw_event(
            event_id="evt_conflict",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payment.refresh_from_db()
        hold = BookingHold.objects.get(pk=self.hold.pk)
        event = WebhookEvent.objects.get(provider_event_id="evt_conflict")
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(event.status, WebhookEvent.Status.FAILED)
        self.assertIn("Booking confirmation after payment SUCCEEDED failed", event.error_message)
        self.assertIn(f"payment_id={self.payment.pk}", event.error_message)
        self.assertIn("context_type=BOOKING", event.error_message)
        self.assertIn(f"context_id={hold.pk}", event.error_message)
        self.assertIn("BookingConflictError", event.error_message)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(BookingService.objects.count(), 0)
        self.assertEqual(BookingStatusHistory.objects.count(), 0)

    def test_order_payment_success_results_in_processed_with_no_error(self):
        """ORDER payment on SUCCEEDED -> WebhookEvent PROCESSED, no error_message, no booking."""
        order_payment = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.ORDER,
            context_id=99999,
            payment_purpose=Payment.Purpose.ORDER_PAYMENT,
            provider=Payment.Provider.STRIPE,
            provider_payment_id="pi_order_success_audit",
            amount=Decimal("10.00"),
            currency="USD",
            status=Payment.Status.PROCESSING,
        )
        raw_body = _raw_event(
            event_id="evt_order_processed",
            event_type="payment_intent.succeeded",
            payment_intent_id=order_payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        order_payment.refresh_from_db()
        event = WebhookEvent.objects.get(provider_event_id="evt_order_processed")
        self.assertEqual(order_payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        self.assertFalse(event.error_message)
        self.assertEqual(Booking.objects.count(), 0)

    def test_same_status_event_is_processed_as_noop(self):
        self.payment.status = Payment.Status.SUCCEEDED
        self.payment.save(update_fields=["status"])
        raw_body = _raw_event(
            event_id="evt_same_status",
            event_type="payment_intent.succeeded",
            payment_intent_id=self.payment.provider_payment_id,
        )

        response = self.post_event(raw_body)

        event = WebhookEvent.objects.get(provider_event_id="evt_same_status")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(event.status, WebhookEvent.Status.PROCESSED)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)


@override_settings(STRIPE_WEBHOOK_SECRET="", ALLOWED_HOSTS=["testserver"])
class StripeWebhookConfigurationTest(TestCase):
    def test_missing_secret_returns_500_without_webhook_event(self):
        raw_body = _raw_event(
            event_id="evt_no_config",
            event_type="payment_intent.succeeded",
            payment_intent_id="pi_no_config",
        )

        response = APIClient().post(
            "/api/webhook/stripe/",
            data=raw_body,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=_signature(raw_body),
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(WebhookEvent.objects.count(), 0)
