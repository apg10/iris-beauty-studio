"""HTTP tests for admin manual/in-person booking payment recording."""

from datetime import UTC, datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.bookings.models import Booking
from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class ManualPaymentAPITest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Manual Pay", slug="manual-pay", legal_name="Manual Pay LLC")
        self.other_tenant = Tenant.objects.create(name="Other Pay", slug="other-pay", legal_name="Other Pay LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.other_location = Location.objects.create(tenant=self.other_tenant, name="Other")
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="Customer")
        self.other_customer = Customer.objects.create(tenant=self.other_tenant, first_name="Other")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="Barber")
        self.other_staff = StaffMember.objects.create(tenant=self.other_tenant, display_name="Other Barber")

        User = get_user_model()
        self.owner = User.objects.create_user(email="manual-owner@test.local", password="secret")
        self.manager = User.objects.create_user(email="manual-manager@test.local", password="secret")
        self.barber = User.objects.create_user(email="manual-barber@test.local", password="secret")
        for user, role in (
            (self.owner, RoleChoices.OWNER),
            (self.manager, RoleChoices.MANAGER),
            (self.barber, RoleChoices.BARBER),
        ):
            TenantMembership.objects.create(
                tenant=self.tenant,
                user=user,
                role=role,
                status=TenantMemberStatus.ACTIVE,
            )

        self.booking = self.create_booking(
            tenant=self.tenant,
            location=self.location,
            customer=self.customer,
            staff_member=self.staff,
        )
        self.other_booking = self.create_booking(
            tenant=self.other_tenant,
            location=self.other_location,
            customer=self.other_customer,
            staff_member=self.other_staff,
        )
        self.client = APIClient()

    def create_booking(self, *, tenant, location, customer, staff_member, remaining=Decimal("40.00")):
        return Booking.objects.create(
            tenant=tenant,
            location=location,
            customer=customer,
            staff_member=staff_member,
            status=Booking.Status.CONFIRMED,
            start_at=datetime(2026, 8, 24, 10, 0, tzinfo=UTC),
            end_at=datetime(2026, 8, 24, 11, 0, tzinfo=UTC),
            total_duration_minutes=60,
            subtotal_amount=Decimal("50.00"),
            deposit_required_amount=Decimal("10.00"),
            deposit_paid_amount=Decimal("10.00"),
            remaining_amount=remaining,
            currency="USD",
            booking_policy_snapshot={"deposit_type": "FIXED"},
            created_by_type=Booking.CreatedByType.ADMIN,
        )

    def authenticate(self, user):
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str(self.tenant.pk))

    def payload(self, **overrides):
        data = {
            "booking_id": self.booking.pk,
            "amount": "15.00",
            "provider": Payment.Provider.CASH,
            "note": "paid at counter",
            "reference": "drawer-1",
        }
        data.update(overrides)
        return data

    def test_owner_can_record_cash_payment_for_own_tenant_booking(self):
        self.authenticate(self.owner)

        response = self.client.post("/api/admin/payments/manual/", self.payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        payment = Payment.objects.get(pk=response.data["id"])
        self.assertEqual(payment.tenant, self.tenant)
        self.assertEqual(payment.customer, self.customer)
        self.assertEqual(payment.context_type, Payment.ContextType.BOOKING)
        self.assertEqual(payment.context_id, self.booking.pk)
        self.assertEqual(payment.payment_purpose, Payment.Purpose.REMAINING_BALANCE)
        self.assertEqual(payment.provider, Payment.Provider.CASH)
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(payment.currency, "USD")
        self.assertEqual(payment.amount, Decimal("15.00"))
        self.assertEqual(payment.metadata["note"], "paid at counter")
        self.assertEqual(payment.metadata["reference"], "drawer-1")
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.remaining_amount, Decimal("25.00"))

    def test_manager_can_record_card_in_person_payment(self):
        self.authenticate(self.manager)

        response = self.client.post(
            "/api/admin/payments/manual/",
            self.payload(provider=Payment.Provider.CARD_IN_PERSON, amount="20.00"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        payment = Payment.objects.get(pk=response.data["id"])
        self.assertEqual(payment.provider, Payment.Provider.CARD_IN_PERSON)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.remaining_amount, Decimal("20.00"))

    def test_manual_provider_is_allowed(self):
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/payments/manual/",
            self.payload(provider=Payment.Provider.MANUAL),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["provider"], Payment.Provider.MANUAL)

    def test_barber_gets_403(self):
        self.authenticate(self.barber)

        response = self.client.post("/api/admin/payments/manual/", self.payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_request_rejected(self):
        response = self.client.post("/api/admin/payments/manual/", self.payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_booking_returns_404(self):
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/payments/manual/",
            self.payload(booking_id=self.other_booking.pk),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(Payment.objects.filter(context_id=self.other_booking.pk).exists())

    def test_invalid_provider_rejected(self):
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/payments/manual/",
            self.payload(provider=Payment.Provider.STRIPE),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_zero_or_negative_amount_rejected(self):
        self.authenticate(self.owner)

        zero = self.client.post("/api/admin/payments/manual/", self.payload(amount="0.00"), format="json")
        negative = self.client.post("/api/admin/payments/manual/", self.payload(amount="-1.00"), format="json")

        self.assertEqual(zero.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(negative.status_code, status.HTTP_400_BAD_REQUEST)

    def test_amount_greater_than_remaining_rejected(self):
        self.authenticate(self.owner)

        response = self.client.post(
            "/api/admin/payments/manual/",
            self.payload(amount="40.01"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Payment.objects.count(), 0)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.remaining_amount, Decimal("40.00"))

    def test_response_excludes_provider_client_secret(self):
        self.authenticate(self.owner)

        response = self.client.post("/api/admin/payments/manual/", self.payload(), format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertNotIn("provider_client_secret", response.data)

    def test_manual_payment_integration_shows_in_booking_payment_summary_partial(self):
        self.authenticate(self.owner)

        payment_response = self.client.post("/api/admin/payments/manual/", self.payload(), format="json")

        self.assertEqual(payment_response.status_code, status.HTTP_201_CREATED)
        booking_id = self.booking.pk

        booking_detail = self.client.get(f"/api/admin/bookings/{booking_id}/")

        self.assertEqual(booking_detail.status_code, status.HTTP_200_OK)
        payment_summary = booking_detail.data["payment_summary"]
        self.assertEqual(payment_summary["paid_amount"], "25.00")
        self.assertEqual(payment_summary["remaining_amount"], "25.00")
        self.assertEqual(payment_summary["payment_status_summary"], "PARTIALLY_PAID")
        self.assertEqual(payment_summary["currency"], "USD")
        self.assertNotIn("provider_client_secret", payment_summary)

    def test_manual_payment_integration_shows_in_booking_payment_summary_fully_paid(self):
        self.authenticate(self.owner)

        first_payment = self.client.post("/api/admin/payments/manual/", self.payload(), format="json")
        self.assertEqual(first_payment.status_code, status.HTTP_201_CREATED)
        self.booking.refresh_from_db()

        full_remaining_payload = {
            "booking_id": self.booking.pk,
            "amount": str(self.booking.remaining_amount),
            "provider": Payment.Provider.CASH,
        }
        second_payment = self.client.post("/api/admin/payments/manual/", full_remaining_payload, format="json")

        self.assertEqual(second_payment.status_code, status.HTTP_201_CREATED)
        booking_id = self.booking.pk

        booking_detail = self.client.get(f"/api/admin/bookings/{booking_id}/")

        self.assertEqual(booking_detail.status_code, status.HTTP_200_OK)
        payment_summary = booking_detail.data["payment_summary"]
        self.assertEqual(payment_summary["remaining_amount"], "0.00")
        self.assertEqual(payment_summary["payment_status_summary"], "PAID")
        self.assertNotIn("provider_client_secret", payment_summary)
