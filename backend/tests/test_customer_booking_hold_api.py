"""HTTP contract tests for customer booking hold endpoint (POST /api/customer/shops/<slug>/booking-holds/).

Exactly two test methods:
1. test_create_valid_hold  – authenticated canonical customer creates a valid hold
2. test_error_cases        – subtests for missing auth, unresolved profile, stale slot
"""

from datetime import UTC, datetime, timedelta
from datetime import time as dt_time

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.availability.models import BlockedTime, StaffSchedule
from apps.bookings.models import BookingHold
from apps.customers.identity import (
    CustomerIdentity,
    CustomerSession,
    _sha256_hex,
)
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant, TenantStatus

User = get_user_model()


class _BookingHoldFixtures:
    """Build tenant/location/service/staff/schedule/fixtures for hold tests."""

    @staticmethod
    def build(tenant_slug="hold-shop"):
        tenant = Tenant.objects.create(name="Hold Shop", slug=tenant_slug)
        location = Location.objects.create(tenant=tenant, name="Main")
        category = ServiceCategory.objects.create(tenant=tenant, name="Cuts")
        service = Service.objects.create(
            tenant=tenant,
            category=category,
            name="Classic Cut",
            price=30.00,
            duration_minutes=60,
            buffer_before_minutes=15,
            buffer_after_minutes=15,
            is_active=True,
        )
        staff = StaffMember.objects.create(
            tenant=tenant,
            display_name="Alex",
            is_active=True,
            is_bookable=True,
        )
        StaffLocation.objects.create(staff_member=staff, location=location)
        ServiceStaff.objects.create(service=service, staff_member=staff, is_active=True)

        # Schedule: Mon-Fri 09:00-17:00
        today = datetime.now(tz=UTC).date()
        days_ahead = (0 - today.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        slot_date = today + timedelta(days=days_ahead)

        StaffSchedule.objects.create(
            tenant=tenant,
            location=location,
            staff_member=staff,
            weekday=slot_date.weekday(),
            start_time=dt_time(9, 0),
            end_time=dt_time(17, 0),
            is_active=True,
        )

        _slot_start = datetime(
            slot_date.year, slot_date.month, slot_date.day, 9, 0, tzinfo=UTC
        )
        return tenant, location, service, staff, slot_date


class BookingHoldCreateTestCase(APITestCase):
    """Test method 1: Authenticated canonical customer creates a valid hold."""

    def setUp(self):
        self.tenant, self.location, self.service, self.staff, self.slot_date = (
            _BookingHoldFixtures.build()
        )
        # Set up default booking policy for quote computation.
        from apps.bookings.models import BookingPolicy

        self.policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.NONE,
            payment_timeout_minutes=720,
            is_default=True,
        )

        # Create customer with matching email for identity linking.
        self.customer_email = "holder@example.com"
        self.customer = Tenant.objects.get(slug=self.tenant.slug).customers.create(
            first_name="Hold", last_name="Customer", email=self.customer_email
        )

        # Create verified identity and link it to the customer.
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email=self.customer_email,
            verified_at=timezone.now(),
        )
        from apps.customers.identity import CustomerIdentityLink

        CustomerIdentityLink.objects.create(identity=self.identity, customer=self.customer)

        # Issue an active session (Bearer token).
        self.raw_token = "test-hold-session-token-abc"
        self.session_hash = _sha256_hex(self.raw_token)
        CustomerSession.objects.create(
            identity=self.identity,
            token_hash=self.session_hash,
            expires_at=timezone.now() + timedelta(hours=1),
        )

        self.url = f"/api/customer/shops/{self.tenant.slug}/booking-holds/"

    def test_create_valid_hold(self):
        """Authenticated canonical customer creates a valid hold: assert HTTP 201,
        server-owned quote/expiry, persisted hold belongs to canonical customer."""
        # The first visible slot is at 09:15 because buffer_before=15 shifts
        # the occupied start (09:00) forward by 15 minutes.
        slot_start = datetime(
            self.slot_date.year, self.slot_date.month, self.slot_date.day, 9, 15, tzinfo=UTC
        )

        response = self.client.post(
            self.url,
            {
                "service_id": self.service.pk,
                "location_id": self.location.pk,
                "staff_member_id": self.staff.pk,
                "start_at": slot_start.isoformat(),
            },
            HTTP_AUTHORIZATION=f"Bearer {self.raw_token}",
        )

        # Assert HTTP 201.
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response_data = response.data

        # Response quote/expiry are server-owned (not client-controlled).
        self.assertIsNotNone(response_data.get("expires_at"))
        self.assertIn("hold_id", response_data)
        self.assertEqual(response_data["status"], "ACTIVE")
        self.assertEqual(int(response_data["service_id"]), self.service.pk)
        self.assertEqual(int(response_data["location_id"]), self.location.pk)
        self.assertEqual(int(response_data["staff_member_id"]), self.staff.pk)
        self.assertIn("currency", response_data)
        self.assertIn("subtotal_amount", response_data)
        self.assertIn("due_now_amount", response_data)
        self.assertIn("remaining_amount", response_data)
        self.assertIn("booking_policy_snapshot", response_data)

        # Persisted hold belongs to canonical customer and has complete quote.
        hold = BookingHold.objects.filter(
            customer=self.customer,
            service=self.service,
            location=self.location,
            staff_member=self.staff,
        ).first()
        self.assertIsNotNone(hold)
        self.assertEqual(hold.status, BookingHold.Status.ACTIVE)
        self.assertIsNotNone(hold.expires_at)
        self.assertIsNotNone(hold.subtotal_amount)
        self.assertIsNotNone(hold.booking_policy_snapshot)

    def test_suspended_tenant_rejects_authenticated_hold_creation(self):
        self.tenant.status = TenantStatus.SUSPENDED
        self.tenant.save(update_fields=["status"])
        slot_start = datetime(
            self.slot_date.year, self.slot_date.month, self.slot_date.day, 9, 15, tzinfo=UTC
        )

        response = self.client.post(
            self.url,
            {
                "service_id": self.service.pk,
                "location_id": self.location.pk,
                "staff_member_id": self.staff.pk,
                "start_at": slot_start.isoformat(),
            },
            HTTP_AUTHORIZATION=f"Bearer {self.raw_token}",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(BookingHold.objects.count(), 0)


class BookingHoldErrorCasesTestCase(APITestCase):
    """Test method 2: Subtests for missing auth, unresolved profile, stale slot."""

    def setUp(self):
        self.tenant, self.location, self.service, self.staff, self.slot_date = (
            _BookingHoldFixtures.build("error-shop")
        )
        from apps.bookings.models import BookingPolicy

        self.policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Default Policy",
            deposit_type=BookingPolicy.DepositType.NONE,
            payment_timeout_minutes=720,
            is_default=True,
        )

        # Customer without a linked identity → unresolved.
        self.unresolved_customer = Tenant.objects.get(slug=self.tenant.slug).customers.create(
            first_name="Unresolved", last_name="User", email="unresolved@example.com"
        )

        # Verified identity with NO links → will raise CustomerProfileUnresolvedError.
        self.identity_no_links = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="nolink@example.com",
            verified_at=timezone.now(),
        )

        self.raw_token_nolinks = "test-nolink-session"
        self.session_hash_nolinks = _sha256_hex(self.raw_token_nolinks)
        CustomerSession.objects.create(
            identity=self.identity_no_links,
            token_hash=self.session_hash_nolinks,
            expires_at=timezone.now() + timedelta(hours=1),
        )

        self.url = f"/api/customer/shops/{self.tenant.slug}/booking-holds/"

    def test_error_cases(self):
        """Subtests for: missing Bearer rejection, unresolved profile 409, stale slot 409."""
        slot_start = datetime(
            self.slot_date.year, self.slot_date.month, self.slot_date.day, 9, 0, tzinfo=UTC
        )

        # -- Subtest 1: Missing Customer Bearer is rejected (401). ----------
        with self.subTest("missing_bearer_rejected"):
            resp = self.client.post(
                self.url,
                {
                    "service_id": self.service.pk,
                    "location_id": self.location.pk,
                    "staff_member_id": self.staff.pk,
                    "start_at": slot_start.isoformat(),
                },
            )
            self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

        # -- Subtest 2: Unresolved canonical customer returns HTTP 409. -------
        with self.subTest("unresolved_customer_returns_409"):
            resp = self.client.post(
                self.url,
                {
                    "service_id": self.service.pk,
                    "location_id": self.location.pk,
                    "staff_member_id": self.staff.pk,
                    "start_at": slot_start.isoformat(),
                },
                HTTP_AUTHORIZATION=f"Bearer {self.raw_token_nolinks}",
            )
            self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(resp.data.get("code"), "CUSTOMER_PROFILE_UNRESOLVED")

        # -- Subtest 3: Stale/unavailable slot returns HTTP 409 SLOT_UNAVAILABLE.
        with self.subTest("stale_slot_returns_409"):
            # Create a valid identity + customer for this test so auth passes.
            valid_customer = Tenant.objects.get(slug=self.tenant.slug).customers.create(
                first_name="Valid", last_name="User", email="valid@example.com"
            )
            valid_identity = CustomerIdentity.objects.create(
                tenant=self.tenant,
                normalized_email="valid@example.com",
                verified_at=timezone.now(),
            )
            from apps.customers.identity import CustomerIdentityLink

            CustomerIdentityLink.objects.create(identity=valid_identity, customer=valid_customer)
            valid_token = "test-valid-session"
            CustomerSession.objects.create(
                identity=valid_identity,
                token_hash=_sha256_hex(valid_token),
                expires_at=timezone.now() + timedelta(hours=1),
            )

            # Block the slot so it becomes unavailable.
            creator = User.objects.create_user(
                email="creator@test.local", password="secret"
            )
            BlockedTime.objects.create(
                tenant=self.tenant,
                staff_member=self.staff,
                location=self.location,
                start_at=slot_start - timedelta(minutes=30),
                end_at=slot_start + timedelta(minutes=90),
                reason="Blocking",
                created_by=creator,
            )

            resp = self.client.post(
                self.url,
                {
                    "service_id": self.service.pk,
                    "location_id": self.location.pk,
                    "staff_member_id": self.staff.pk,
                    "start_at": slot_start.isoformat(),
                },
                HTTP_AUTHORIZATION=f"Bearer {valid_token}",
            )
            self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(resp.data.get("code"), "SLOT_UNAVAILABLE")
