"""Contract tests for anonymous hold, Checkout Session, status and webhook flow."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.availability.models import StaffSchedule
from apps.bookings.models import Booking, BookingHold, BookingPolicy
from apps.payments.models import Payment, WebhookEvent
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant, TenantStatus


class CustomerBookingConfirmationFlowTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.tenant = Tenant.objects.create(name="Guest Shop", slug="guest-shop", legal_name="Guest LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=ServiceCategory.objects.create(tenant=self.tenant, name="Cuts"),
            name="Cut",
            price=Decimal("40.00"),
            duration_minutes=30,
            currency="USD",
        )
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        ServiceStaff.objects.create(service=self.service, staff_member=self.staff, is_active=True)
        self.policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Deposit",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("10.00"),
            payment_timeout_minutes=5,
            is_default=True,
        )
        today = datetime.now(tz=UTC).date()
        slot_date = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
        StaffSchedule.objects.create(
            tenant=self.tenant,
            location=self.location,
            staff_member=self.staff,
            weekday=slot_date.weekday(),
            start_time=time(9),
            end_time=time(17),
        )
        self.slot = datetime(slot_date.year, slot_date.month, slot_date.day, 9, tzinfo=UTC)
        self.hold_url = f"/api/customer/shops/{self.tenant.slug}/bookings/hold/"

    def create_hold(self):
        response = self.client.post(
            self.hold_url,
            {
                "service_id": self.service.pk,
                "location_id": self.location.pk,
                "staff_member_id": self.staff.pk,
                "start_at": self.slot.isoformat(),
                "customer": {"first_name": "Guest", "email": "guest@example.com"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="hold-key-1",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return response

    def test_guest_hold_is_owned_by_one_time_capability_and_idempotent(self):
        first = self.create_hold()
        self.assertIn("guest_token", first.data)
        raw_token = first.data["guest_token"]
        hold = BookingHold.objects.get(pk=first.data["hold_id"])
        self.assertEqual(hold.guest_token_hash, hashlib.sha256(raw_token.encode()).hexdigest())
        self.assertIsNotNone(hold.idempotency_key)
        replay = self.client.post(
            self.hold_url,
            {
                "service_id": self.service.pk,
                "location_id": self.location.pk,
                "staff_member_id": self.staff.pk,
                "start_at": self.slot.isoformat(),
                "customer": {"first_name": "Guest", "email": "guest@example.com"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="hold-key-1",
        )
        self.assertEqual(replay.status_code, status.HTTP_200_OK)
        self.assertNotIn("guest_token", replay.data)
        self.assertEqual(BookingHold.objects.count(), 1)
        status_response = self.client.get(
            f"{self.hold_url}{hold.pk}/status/",
            HTTP_X_BOOKING_CAPABILITY=raw_token,
        )
        self.assertEqual(status_response.status_code, status.HTTP_200_OK)

    def test_guest_capability_is_not_accepted_as_bearer_authorization(self):
        response = self.create_hold()
        token = response.data["guest_token"]
        hold_id = response.data["hold_id"]

        bearer_response = self.client.get(
            f"{self.hold_url}{hold_id}/status/",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        explicit_response = self.client.get(
            f"{self.hold_url}{hold_id}/status/",
            HTTP_X_BOOKING_CAPABILITY=token,
        )

        self.assertEqual(bearer_response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(explicit_response.status_code, status.HTTP_200_OK)

    def test_suspended_tenant_cannot_create_or_access_guest_holds(self):
        response = self.create_hold()
        token = response.data["guest_token"]
        hold_id = response.data["hold_id"]
        self.tenant.status = TenantStatus.SUSPENDED
        self.tenant.save(update_fields=["status"])

        create_response = self.client.post(
            self.hold_url,
            {
                "service_id": self.service.pk,
                "location_id": self.location.pk,
                "staff_member_id": self.staff.pk,
                "start_at": self.slot.isoformat(),
                "customer": {"first_name": "Second", "email": "second@example.com"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="hold-key-2",
        )
        checkout_response = self.client.post(
            f"{self.hold_url}{hold_id}/pay/",
            {},
            HTTP_X_BOOKING_CAPABILITY=token,
            HTTP_IDEMPOTENCY_KEY="checkout-key-2",
        )
        status_response = self.client.get(
            f"{self.hold_url}{hold_id}/status/",
            HTTP_X_BOOKING_CAPABILITY=token,
        )

        self.assertEqual(create_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(checkout_response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(status_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_nested_guest_contact_fields_are_strictly_validated(self):
        base_payload = {
            "service_id": self.service.pk,
            "location_id": self.location.pk,
            "staff_member_id": self.staff.pk,
            "start_at": self.slot.isoformat(),
        }
        invalid_contacts = (
            {"email": "not-an-email"},
            {"first_name": "x" * 151},
            {"phone": 3000000000},
        )

        for index, contact in enumerate(invalid_contacts):
            with self.subTest(contact=contact):
                response = self.client.post(
                    self.hold_url,
                    {**base_payload, "customer": contact},
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=f"invalid-contact-{index}",
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(BookingHold.objects.count(), 0)

    @override_settings(STRIPE_SECRET_KEY="sk_test_fake", STRIPE_WEBHOOK_SECRET="whsec_test")
    @patch("apps.payments.domain.get_checkout_session_provider")
    def test_checkout_session_and_completed_webhook_confirm_once(self, get_provider):
        fake = MagicMock()
        fake.create_session.return_value = (
            "cs_test_123",
            "https://checkout.stripe.test/cs_test_123",
            "pi_test_checkout_123",
        )
        get_provider.return_value = fake
        response = self.create_hold()
        token = response.data["guest_token"]
        hold_id = response.data["hold_id"]
        hold_before_catalog_edit = BookingHold.objects.get(pk=hold_id)
        expected_hold_snapshot = {
            "service_name": hold_before_catalog_edit.service_name_snapshot,
            "service_price": hold_before_catalog_edit.service_price_snapshot,
            "duration_minutes": hold_before_catalog_edit.duration_minutes_snapshot,
            "buffer_before_minutes": hold_before_catalog_edit.buffer_before_minutes_snapshot,
            "buffer_after_minutes": hold_before_catalog_edit.buffer_after_minutes_snapshot,
            "policy": hold_before_catalog_edit.booking_policy_snapshot,
            "subtotal": hold_before_catalog_edit.subtotal_amount,
            "due_now": hold_before_catalog_edit.due_now_amount,
            "remaining": hold_before_catalog_edit.remaining_amount,
            "currency": hold_before_catalog_edit.currency,
        }
        pay = self.client.post(
            f"{self.hold_url}{hold_id}/pay/",
            {},
            HTTP_X_BOOKING_CAPABILITY=token,
            HTTP_IDEMPOTENCY_KEY="checkout-key-1",
        )
        self.assertEqual(pay.status_code, status.HTTP_201_CREATED, pay.data)
        payment = Payment.objects.get(pk=pay.data["payment_id"])
        self.assertEqual(payment.provider_checkout_session_id, "cs_test_123")
        self.assertEqual(payment.provider_payment_id, "pi_test_checkout_123")
        expected_key = "barberos:checkout:" + hashlib.sha256(
            f"{hold_id}:{BookingHold.objects.get(pk=hold_id).guest_token_hash}".encode()
        ).hexdigest()
        self.assertEqual(payment.idempotency_key, expected_key)
        self.assertNotIn(token, payment.idempotency_key)
        # The checkout quote must remain authoritative even if the catalog is
        # edited while the customer is completing payment.
        self.service.name = "Changed after hold"
        self.service.price = Decimal("90.00")
        self.service.duration_minutes = 60
        self.service.buffer_before_minutes = 10
        self.service.buffer_after_minutes = 5
        self.service.save(
            update_fields=[
                "name",
                "price",
                "duration_minutes",
                "buffer_before_minutes",
                "buffer_after_minutes",
            ]
        )
        payload = json.dumps({
            "id": "evt_checkout_1",
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_test_123", "payment_status": "paid"}},
        }, separators=(",", ":")).encode()
        timestamp = "1700000000"
        digest = hmac.new(b"whsec_test", timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
        webhook = self.client.post(
            "/api/webhook/stripe/",
            payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=f"t={timestamp},v1={digest}",
        )
        self.assertEqual(webhook.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        hold = BookingHold.objects.get(pk=hold_id)
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(hold.status, BookingHold.Status.CONFIRMED)
        self.assertEqual(Booking.objects.count(), 1)
        booking = Booking.objects.get()
        self.assertEqual(booking.created_by_type, Booking.CreatedByType.CUSTOMER)
        self.assertEqual(booking.subtotal_amount, expected_hold_snapshot["subtotal"])
        self.assertEqual(booking.deposit_required_amount, expected_hold_snapshot["due_now"])
        self.assertEqual(booking.deposit_paid_amount, expected_hold_snapshot["due_now"])
        self.assertEqual(booking.remaining_amount, expected_hold_snapshot["remaining"])
        self.assertEqual(booking.currency, expected_hold_snapshot["currency"])
        self.assertEqual(booking.booking_policy_snapshot, expected_hold_snapshot["policy"])
        self.assertEqual(booking.total_duration_minutes, 30)
        self.assertEqual(booking.start_at, self.slot)
        self.assertEqual(booking.end_at, self.slot + timedelta(minutes=30))
        booked_service = booking.services.get()
        self.assertEqual(booked_service.service_name_snapshot, expected_hold_snapshot["service_name"])
        self.assertEqual(booked_service.price_snapshot, expected_hold_snapshot["service_price"])
        self.assertEqual(
            booked_service.duration_minutes_snapshot,
            expected_hold_snapshot["duration_minutes"],
        )
        self.assertEqual(
            booked_service.buffer_before_minutes_snapshot,
            expected_hold_snapshot["buffer_before_minutes"],
        )
        self.assertEqual(
            booked_service.buffer_after_minutes_snapshot,
            expected_hold_snapshot["buffer_after_minutes"],
        )
        self.assertEqual(WebhookEvent.objects.count(), 1)

    @override_settings(STRIPE_SECRET_KEY="sk_test_fake", STRIPE_WEBHOOK_SECRET="whsec_test")
    @patch("apps.payments.domain.get_checkout_session_provider")
    def test_checkout_completed_unpaid_does_not_confirm(self, get_provider):
        fake = MagicMock()
        fake.create_session.return_value = ("cs_test_unpaid", "https://checkout.stripe.test/cs_test_unpaid")
        get_provider.return_value = fake
        response = self.create_hold()
        pay = self.client.post(
            f"{self.hold_url}{response.data['hold_id']}/pay/",
            {},
            HTTP_X_BOOKING_CAPABILITY=response.data["guest_token"],
            HTTP_IDEMPOTENCY_KEY="checkout-key-unpaid",
        )
        payment = Payment.objects.get(pk=pay.data["payment_id"])
        payload = json.dumps({
            "id": "evt_checkout_unpaid",
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_test_unpaid", "payment_status": "unpaid"}},
        }, separators=(",", ":")).encode()
        timestamp = "1700000001"
        digest = hmac.new(b"whsec_test", timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()

        webhook = self.client.post(
            "/api/webhook/stripe/",
            payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=f"t={timestamp},v1={digest}",
        )

        self.assertEqual(webhook.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        hold = BookingHold.objects.get(pk=response.data["hold_id"])
        self.assertEqual(payment.status, Payment.Status.PROCESSING)
        self.assertEqual(hold.status, BookingHold.Status.ACTIVE)
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(WebhookEvent.objects.get().status, WebhookEvent.Status.FAILED)

    @override_settings(STRIPE_SECRET_KEY="sk_test_fake")
    @patch("apps.payments.domain.get_checkout_session_provider")
    def test_checkout_rejects_hold_with_less_than_stripe_minimum_lifetime(self, get_provider):
        fake = MagicMock()
        get_provider.return_value = fake
        response = self.create_hold()
        hold = BookingHold.objects.get(pk=response.data["hold_id"])
        hold.expires_at = timezone.now() + timedelta(minutes=29)
        hold.save(update_fields=["expires_at"])

        pay = self.client.post(
            f"{self.hold_url}{hold.pk}/pay/",
            {},
            HTTP_X_BOOKING_CAPABILITY=response.data["guest_token"],
            HTTP_IDEMPOTENCY_KEY="checkout-key-too-late",
        )

        self.assertEqual(pay.status_code, status.HTTP_409_CONFLICT)
        self.assertFalse(Payment.objects.filter(context_id=hold.pk).exists())
        fake.create_session.assert_not_called()
