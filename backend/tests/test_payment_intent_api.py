"""HTTP tests for the payment intent API endpoint."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.bookings.models import (
    Booking,
    BookingHold,
    BookingPolicy,
    BookingStatusHistory,
)
from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


def aware(hour, minute=0):
    return datetime(2026, 8, 17, hour, minute, tzinfo=UTC).isoformat()


class PaymentIntentAPI_BookingHoldIntentTest(TestCase):

    def setUp(self):
        self.tenant = Tenant.objects.create(name="Int Shop", slug="int-shop", legal_name="Int Shop LLC")
        self.other_tenant = Tenant.objects.create(name="Other Int", slug="other-int", legal_name="Other INT LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.location2 = Location.objects.create(tenant=self.other_tenant, name="Other")
        User = get_user_model()
        self.owner = User.objects.create_user(email="owner@intent.test", password="sec")
        self.manager = User.objects.create_user(email="mgr@intent.test", password="sec")
        self.barber = User.objects.create_user(email="barber@intent.test", password="sec")
        for user, role in [(self.owner, RoleChoices.OWNER), (self.manager, RoleChoices.MANAGER), (self.barber, RoleChoices.BARBER)]:
            TenantMembership.objects.create(tenant=self.tenant, user=user, role=role, status=TenantMemberStatus.ACTIVE)
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="IntC")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="IntS", is_bookable=True)
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        cat = ServiceCategory.objects.create(tenant=self.tenant, name="Cats")
        self.service = Service.objects.create(tenant=self.tenant, category=cat, name="IntService", price=Decimal("100.00"), duration_minutes=60)
        self.policy = BookingPolicy.objects.create(tenant=self.tenant, name="IntPol", deposit_type=BookingPolicy.DepositType.FIXED, deposit_value=Decimal("25.00"), is_default=True)
        now = datetime.now(tz=UTC)
        self.hold = BookingHold.objects.create(
            tenant=self.tenant, location=self.location, customer=self.customer, staff_member=self.staff, service=self.service,
            start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )
        # hold for the other tenant — used to test cross-tenant 404
        other_staff = StaffMember.objects.create(tenant=self.other_tenant, display_name="OtherStaff", is_bookable=True)
        self.other_location2 = Location.objects.create(tenant=self.other_tenant, name="Loc2")
        self.other_cat = ServiceCategory.objects.create(tenant=self.other_tenant, name="OCats")
        self.other_service = Service.objects.create(tenant=self.other_tenant, category=self.other_cat, name="OtherS", price=Decimal("50.00"), duration_minutes=30)
        self.other_hold = BookingHold.objects.create(
            tenant=self.other_tenant, location=self.location2, customer=self.customer, staff_member=other_staff, service=self.other_service,
            start_at=now + timedelta(hours=4), end_at=now + timedelta(hours=5),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )
        self.client = APIClient()

    def authenticate(self, user):
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str(self.tenant.pk))

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_owner_can_create_intent_for_active_hold(self, mock_get):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_test1", "cs_test1")
        mock_get.return_value = fake
        self.authenticate(self.owner)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNotNone(response.data["payment_id"])
        self.assertIsNotNone(response.data["booking_hold_id"])
        self.assertEqual(response.data["provider"], Payment.Provider.STRIPE)
        self.assertIsNotNone(response.data["provider_payment_id"])
        self.assertIsNotNone(response.data["provider_client_secret"])
        self.assertEqual(Decimal(str(response.data["amount"])), Decimal("25.00"))
        self.assertEqual(response.data["currency"], "USD")
        self.assertEqual(response.data["status"], Payment.Status.PROCESSING)

        paid = Payment.objects.get(pk=response.data["payment_id"])
        self.assertEqual(paid.context_type, Payment.ContextType.BOOKING)
        self.assertEqual(paid.context_id, self.hold.pk)
        self.assertEqual(paid.payment_purpose, Payment.Purpose.DEPOSIT)
        self.hold.refresh_from_db()
        self.assertEqual(self.hold.payment_id, paid.pk)

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_manager_can_create_intent_for_active_hold(self, mock_get):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_test2", "cs_test2")
        mock_get.return_value = fake
        self.authenticate(self.manager)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_barber_receives_403(self):
        self.authenticate(self.barber)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_hold_returns_404(self):
        self.authenticate(self.owner)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.other_hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_created_payment_is_tenant_scoped(self, mock_get):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_ts", "cs_ts")
        mock_get.return_value = fake
        self.authenticate(self.owner)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        paid = Payment.objects.get(pk=response.data["payment_id"])
        self.assertEqual(paid.tenant, self.tenant)

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_client_cannot_override_backend_owned_values(self, mock_get):
        fake = MagicMock()
        fake.create_intent.return_value = ("pi_orig", "cs_orig")
        mock_get.return_value = fake
        self.authenticate(self.owner)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/", {
            "amount": 999,
            "status": "SUCCEEDED",
            "provider_payment_id": "client_set",
            "provider_client_secret": "secret_override",
        }, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        paid = Payment.objects.get(pk=response.data["payment_id"])
        self.assertEqual(paid.amount, Decimal("25.00"))
        self.assertEqual(paid.status, Payment.Status.PROCESSING)
        self.assertEqual(paid.provider_payment_id, "pi_orig")

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_existing_processing_payment_returns_200_no_duplicate(self, mock_get):
        paid = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=self.hold.pk,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("25.00"),
            currency="USD",
            status=Payment.Status.PROCESSING,
            provider_payment_id="pi_existing",
            provider_client_secret="cs_existing",
        )
        self.hold.payment = paid
        self.hold.save(update_fields=["payment"])
        self.authenticate(self.owner)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["payment_id"], paid.pk)
        self.assertEqual(response.data["provider_payment_id"], "pi_existing")
        self.assertEqual(Payment.objects.count(), 1)
        mock_get.assert_not_called()

    def test_default_not_configured_provider_returns_503_without_payment(self):
        self.authenticate(self.owner)

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(Payment.objects.count(), 0)
        self.hold.refresh_from_db()
        self.assertIsNone(self.hold.payment_id)

    def test_no_booking_created_by_payment_intent(self):
        mock_provider = MagicMock()
        mock_provider.create_intent.return_value = ("pi_nobook", "cs_nobook")
        with patch("apps.payments.domain.get_payment_intent_provider", return_value=mock_provider):
            self.authenticate(self.owner)
            response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            # Even if it succeeded at 201 in an unmocked scenario, check no booking created
            self.assertEqual(Booking.objects.count(), 0)

    def test_no_booking_status_history_created_by_payment_intent(self):
        mock_provider = MagicMock()
        mock_provider.create_intent.return_value = ("pi_nohistory", "cs_nohistory")
        with patch("apps.payments.domain.get_payment_intent_provider", return_value=mock_provider):
            self.authenticate(self.owner)
            response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(BookingStatusHistory.objects.count(), 0)


class PaymentIntentAPIMissingPolicyTest(TestCase):

    def setUp(self):
        self.tenant = Tenant.objects.create(name="NoPol", slug="nopol-tenant", legal_name="NoPol LLC")
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        User = get_user_model()
        self.owner = User.objects.create_user(email="nopol@intent.test", password="sec")
        TenantMembership.objects.create(tenant=self.tenant, user=self.owner, role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
        self.customer = Customer.objects.create(tenant=self.tenant, first_name="NoPolC")
        self.staff = StaffMember.objects.create(tenant=self.tenant, display_name="NoPolS", is_bookable=True)
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        cat = ServiceCategory.objects.create(tenant=self.tenant, name="NpCat")
        ServiceCategory.objects.get(name="NpCat", tenant=self.tenant)
        self.service = Service.objects.create(tenant=self.tenant, category=cat, name="NoPolSv", price=Decimal("100.00"), duration_minutes=60)
        now = datetime.now(tz=UTC)
        self.hold = BookingHold.objects.create(
            tenant=self.tenant, location=self.location, customer=self.customer, staff_member=self.staff, service=self.service,
            start_at=now + timedelta(hours=2), end_at=now + timedelta(hours=3),
            expires_at=now + timedelta(days=1), status=BookingHold.Status.ACTIVE,
        )
        self.client = APIClient()

    def authenticate(self):
        self.client.force_login(self.owner)
        self.client.credentials(HTTP_X_TENANT_ID=str(self.tenant.pk))

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_missing_effective_policy_returns_400_no_payment(self, mock_get):
        self.authenticate()

        response = self.client.post(f"/api/admin/payments/booking-holds/{self.hold.pk}/intent/")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("effective booking policy", response.data["detail"])
        self.assertEqual(Payment.objects.count(), 0)
        self.hold.refresh_from_db()
        self.assertIsNone(self.hold.payment_id)
        mock_get.assert_not_called()
