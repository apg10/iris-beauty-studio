"""HTTP contracts for the customer-owned BookingHold PaymentIntent endpoint."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.bookings.models import BookingHold
from apps.customers.identity import (
    CustomerIdentity,
    CustomerIdentityLink,
    CustomerSession,
    _sha256_hex,
)
from apps.customers.models import Customer
from apps.payments.domain import (
    PaymentProviderConfigurationError,
    PaymentProviderRetryableError,
)
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class CustomerPaymentIntentAPITestCase(APITestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Customer Pay Shop", slug="customer-pay-shop")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Customer Cut",
            price=Decimal("30.00"),
            duration_minutes=30,
        )
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        self.customer, self.raw_token = self._create_customer_session("owner@example.com")
        self.hold = self._create_quoted_hold(customer=self.customer)

    def _create_customer_session(self, email: str):
        customer = Customer.objects.create(tenant=self.tenant, first_name="Owner", email=email)
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email=email,
            verified_at=timezone.now(),
        )
        CustomerIdentityLink.objects.create(identity=identity, customer=customer)
        raw_token = f"session-{email}"
        CustomerSession.objects.create(
            identity=identity,
            token_hash=_sha256_hex(raw_token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        return customer, raw_token

    def _create_quoted_hold(self, *, customer, status_value=BookingHold.Status.ACTIVE):
        now = timezone.now()
        return BookingHold.objects.create(
            tenant=self.tenant,
            location=self.location,
            customer=customer,
            staff_member=self.staff,
            service=self.service,
            start_at=now + timedelta(hours=2),
            end_at=now + timedelta(hours=2, minutes=30),
            expires_at=now + timedelta(minutes=30),
            status=status_value,
            service_name_snapshot="Customer Cut",
            service_price_snapshot=Decimal("30.00"),
            duration_minutes_snapshot=30,
            currency="USD",
            subtotal_amount=Decimal("30.00"),
            due_now_amount=Decimal("10.00"),
            remaining_amount=Decimal("20.00"),
            booking_policy_snapshot={"deposit_type": "FIXED"},
        )

    def _url(self, hold=None, tenant=None):
        hold = hold or self.hold
        tenant = tenant or self.tenant
        return f"/api/customer/shops/{tenant.slug}/booking-holds/{hold.pk}/payment-intent/"

    def _post(self, *, hold=None, token=None, key="intent-key", tenant=None):
        headers = {}
        if token is not None:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        if key is not None:
            headers["HTTP_IDEMPOTENCY_KEY"] = key
        return self.client.post(self._url(hold=hold, tenant=tenant), {}, **headers)

    def _provider(self, payment_id="pi_customer", client_secret="cs_customer"):
        provider = MagicMock()
        provider.create_intent.return_value = (payment_id, client_secret)
        return provider

    def test_owner_creates_intent_with_safe_uuid_response(self):
        provider = self._provider()
        with patch("apps.payments.domain.get_payment_intent_provider", return_value=provider):
            response = self._post(token=self.raw_token)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            set(response.data),
            {
                "payment_id",
                "booking_hold_id",
                "provider",
                "provider_client_secret",
                "amount",
                "currency",
                "status",
            },
        )
        self.assertEqual(response.data["booking_hold_id"], self.hold.pk)
        self.assertEqual(response.data["provider_client_secret"], "cs_customer")
        self.assertNotIn("provider_payment_id", response.data)
        provider.create_intent.assert_called_once()

    def test_same_key_returns_existing_intent_without_duplicate_provider_call(self):
        provider = self._provider()
        with patch("apps.payments.domain.get_payment_intent_provider", return_value=provider):
            first = self._post(token=self.raw_token, key="same-key")
            second = self._post(token=self.raw_token, key="same-key")

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(first.data["payment_id"], second.data["payment_id"])
        self.assertEqual(first.data["provider_client_secret"], second.data["provider_client_secret"])
        self.assertEqual(Payment.objects.count(), 1)
        provider.create_intent.assert_called_once()

    def test_idempotency_key_validation_creates_no_payment(self):
        provider = self._provider()
        cases = {
            "missing": None,
            "blank": "   ",
            "overlong": "a" * 256,
        }
        for label, key in cases.items():
            with self.subTest(label=label), patch(
                "apps.payments.domain.get_payment_intent_provider", return_value=provider
            ):
                response = self._post(token=self.raw_token, key=key)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(response.data["code"], {"MISSING_IDEMPOTENCY_KEY", "INVALID_IDEMPOTENCY_KEY"})
        self.assertFalse(Payment.objects.exists())
        provider.create_intent.assert_not_called()

    def test_missing_or_cross_tenant_bearer_is_rejected_before_hold_access(self):
        missing = self._post(token=None)
        self.assertEqual(missing.status_code, status.HTTP_401_UNAUTHORIZED)

        other_tenant = Tenant.objects.create(name="Other Pay Shop", slug="other-pay-shop")
        other_customer = Customer.objects.create(tenant=other_tenant, first_name="Other", email="other@example.com")
        other_identity = CustomerIdentity.objects.create(
            tenant=other_tenant,
            normalized_email="other@example.com",
            verified_at=timezone.now(),
        )
        CustomerIdentityLink.objects.create(identity=other_identity, customer=other_customer)
        other_token = "other-session"
        CustomerSession.objects.create(
            identity=other_identity,
            token_hash=_sha256_hex(other_token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        cross_tenant = self._post(token=other_token)
        self.assertEqual(cross_tenant.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(Payment.objects.exists())

    def test_foreign_hold_is_generic_not_found_without_payment(self):
        other_customer, _other_token = self._create_customer_session("other-owner@example.com")
        foreign_hold = self._create_quoted_hold(customer=other_customer)
        response = self._post(hold=foreign_hold, token=self.raw_token)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data["code"], "BOOKING_HOLD_NOT_FOUND")
        self.assertFalse(Payment.objects.exists())

    def test_unresolved_customer_returns_conflict_without_payment(self):
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="unresolved@example.com",
            verified_at=timezone.now(),
        )
        token = "unresolved-session"
        CustomerSession.objects.create(
            identity=identity,
            token_hash=_sha256_hex(token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        response = self._post(token=token)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "CUSTOMER_PROFILE_UNRESOLVED")
        self.assertFalse(Payment.objects.exists())

    def test_unavailable_or_legacy_quote_hold_returns_conflict_without_payment(self):
        expired = self._create_quoted_hold(customer=self.customer, status_value=BookingHold.Status.EXPIRED)
        legacy = self._create_quoted_hold(customer=self.customer)
        BookingHold.objects.filter(pk=legacy.pk).update(
            service_name_snapshot=None,
            service_price_snapshot=None,
            duration_minutes_snapshot=None,
            currency=None,
            subtotal_amount=None,
            due_now_amount=None,
            remaining_amount=None,
            booking_policy_snapshot=None,
        )
        for hold, code in ((expired, "HOLD_UNAVAILABLE"), (legacy, "QUOTE_UNAVAILABLE")):
            with self.subTest(code=code):
                response = self._post(hold=hold, token=self.raw_token, key=f"{code}-key")
                self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
                self.assertEqual(response.data["code"], code)
        self.assertFalse(Payment.objects.exists())

    def test_provider_errors_are_sanitized_and_create_no_payment(self):
        for error in (
            PaymentProviderConfigurationError("secret configuration detail"),
            PaymentProviderRetryableError("raw provider detail"),
        ):
            with self.subTest(error=error.__class__.__name__), patch(
                "apps.payments.domain.get_payment_intent_provider", side_effect=error
            ):
                response = self._post(token=self.raw_token, key=error.__class__.__name__)
                self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
                self.assertEqual(response.data["code"], "PAYMENT_UNAVAILABLE")
                self.assertNotIn(str(error), str(response.data))
        self.assertFalse(Payment.objects.exists())
