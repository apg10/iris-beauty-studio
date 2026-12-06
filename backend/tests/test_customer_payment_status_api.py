"""HTTP contracts for customer-owned BookingHold payment status reads."""

from datetime import timedelta
from decimal import Decimal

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
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class CustomerPaymentStatusAPITestCase(APITestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Customer Status Shop", slug="customer-status-shop")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Cuts")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Status Cut",
            price=Decimal("30.00"),
            duration_minutes=30,
        )
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Alex", is_bookable=True)
        self.customer, self.raw_token = self._create_customer_session("owner-status@example.com")
        self.hold = self._create_hold(customer=self.customer)
        self.payment = self._create_payment(hold=self.hold, customer=self.customer)

    def _create_customer_session(self, email: str):
        customer = Customer.objects.create(tenant=self.tenant, first_name="Owner", email=email)
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email=email,
            verified_at=timezone.now(),
        )
        CustomerIdentityLink.objects.create(identity=identity, customer=customer)
        raw_token = f"status-session-{email}"
        CustomerSession.objects.create(
            identity=identity,
            token_hash=_sha256_hex(raw_token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        return customer, raw_token

    def _create_hold(self, *, customer, status_value=BookingHold.Status.ACTIVE):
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
        )

    def _create_payment(self, *, hold, customer, status_value=Payment.Status.PENDING):
        payment = Payment.objects.create(
            tenant=self.tenant,
            customer=customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            provider_payment_id=f"pi_customer_status_{hold.pk}",
            provider_client_secret=f"cs_customer_status_{hold.pk}",
            amount=Decimal("10.00"),
            currency="USD",
            status=status_value,
            metadata={"tenant_id": self.tenant.pk, "internal": "hidden"},
        )
        hold.payment = payment
        hold.save(update_fields=["payment"])
        return payment

    def _url(self, hold=None, tenant=None):
        hold = hold or self.hold
        tenant = tenant or self.tenant
        return f"/api/customer/shops/{tenant.slug}/booking-holds/{hold.pk}/payment-status/"

    def _get(self, *, hold=None, token=None, tenant=None):
        headers = {}
        if token is not None:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        return self.client.get(self._url(hold=hold, tenant=tenant), **headers)

    def test_owner_reads_safe_pending_status_without_mutation(self):
        response = self._get(token=self.raw_token)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(response.data),
            {"payment_id", "booking_hold_id", "status", "provider", "amount", "currency", "expires_at"},
        )
        self.assertEqual(response.data["payment_id"], self.payment.pk)
        self.assertEqual(response.data["booking_hold_id"], self.hold.pk)
        self.assertEqual(response.data["status"], Payment.Status.PENDING)
        self.assertNotIn("provider_client_secret", response.data)
        self.assertNotIn("provider_payment_id", response.data)
        self.assertNotIn("metadata", response.data)
        self.payment.refresh_from_db()
        self.hold.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.hold.status, BookingHold.Status.ACTIVE)

    def test_owner_reads_all_checkout_terminal_and_inflight_states(self):
        for payment_status in (
            Payment.Status.PROCESSING,
            Payment.Status.SUCCEEDED,
            Payment.Status.FAILED,
            Payment.Status.CANCELLED,
        ):
            with self.subTest(payment_status=payment_status):
                Payment.objects.filter(pk=self.payment.pk).update(status=payment_status)
                response = self._get(token=self.raw_token)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.data["status"], payment_status)

    def test_confirmed_hold_with_succeeded_payment_is_read_only(self):
        BookingHold.objects.filter(pk=self.hold.pk).update(status=BookingHold.Status.CONFIRMED)
        Payment.objects.filter(pk=self.payment.pk).update(status=Payment.Status.SUCCEEDED)

        response = self._get(token=self.raw_token)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], Payment.Status.SUCCEEDED)
        self.hold.refresh_from_db()
        self.payment.refresh_from_db()
        self.assertEqual(self.hold.status, BookingHold.Status.CONFIRMED)
        self.assertEqual(self.payment.status, Payment.Status.SUCCEEDED)

    def test_owned_hold_without_payment_is_generic_not_found(self):
        hold = self._create_hold(customer=self.customer)
        response = self._get(hold=hold, token=self.raw_token)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data["code"], "PAYMENT_NOT_FOUND")

    def test_foreign_customer_hold_is_generic_not_found(self):
        other_customer, _other_token = self._create_customer_session("other-status@example.com")
        hold = self._create_hold(customer=other_customer)
        self._create_payment(hold=hold, customer=other_customer)

        response = self._get(hold=hold, token=self.raw_token)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data["code"], "BOOKING_HOLD_NOT_FOUND")

    def test_missing_or_cross_tenant_bearer_is_rejected(self):
        missing = self._get(token=None)
        self.assertEqual(missing.status_code, status.HTTP_401_UNAUTHORIZED)

        other_tenant = Tenant.objects.create(name="Other Status Shop", slug="other-status-shop")
        other_customer = Customer.objects.create(tenant=other_tenant, first_name="Other", email="cross@example.com")
        other_identity = CustomerIdentity.objects.create(
            tenant=other_tenant,
            normalized_email="cross@example.com",
            verified_at=timezone.now(),
        )
        CustomerIdentityLink.objects.create(identity=other_identity, customer=other_customer)
        cross_token = "cross-status-session"
        CustomerSession.objects.create(
            identity=other_identity,
            token_hash=_sha256_hex(cross_token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        cross_tenant = self._get(token=cross_token)
        self.assertEqual(cross_tenant.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unresolved_identity_returns_conflict(self):
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="unresolved-status@example.com",
            verified_at=timezone.now(),
        )
        token = "unresolved-status-session"
        CustomerSession.objects.create(
            identity=identity,
            token_hash=_sha256_hex(token),
            expires_at=timezone.now() + timedelta(hours=1),
        )

        response = self._get(token=token)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "CUSTOMER_PROFILE_UNRESOLVED")
