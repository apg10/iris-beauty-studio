"""PostgreSQL-only regression coverage for customer payment hold locking.

The production payment functions lock BookingHold rows. SQLite cannot expose
PostgreSQL's nullable-outer-join FOR UPDATE error, so this proof is skipped
under the default SQLite test settings and run with ``--ds=config.settings``.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import TransactionTestCase

from apps.bookings.models import BookingHold, BookingPolicy
from apps.customers.models import Customer
from apps.payments.domain import (
    create_booking_hold_payment_intent,
    create_customer_booking_hold_payment_intent,
)
from apps.payments.models import Payment
from apps.services.models import Service, ServiceCategory
from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


@skipUnless(
    connection.vendor == "postgresql",
    "PostgreSQL nullable FOR UPDATE regression proof; run with --ds=config.settings",
)
class CustomerPaymentHoldLockingPostgresTest(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Payment Lock Shop",
            slug="payment-lock-shop",
            legal_name="Payment Lock Shop LLC",
        )
        self.location = Location.objects.create(tenant=self.tenant, name="Main")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Demo",
            email="payment-lock@example.test",
        )
        self.staff = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Technician",
            is_bookable=True,
        )
        StaffLocation.objects.create(staff_member=self.staff, location=self.location)
        category = ServiceCategory.objects.create(tenant=self.tenant, name="Services")
        self.service = Service.objects.create(
            tenant=self.tenant,
            category=category,
            name="Service",
            price=Decimal("100.00"),
            duration_minutes=60,
            currency="USD",
        )
        self.policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Deposit",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("30.00"),
            is_default=True,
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
            expires_at=now + timedelta(days=1),
            status=BookingHold.Status.ACTIVE,
            service_name_snapshot="Service",
            service_price_snapshot=Decimal("100.00"),
            duration_minutes_snapshot=60,
            buffer_before_minutes_snapshot=0,
            buffer_after_minutes_snapshot=0,
            currency="USD",
            subtotal_amount=Decimal("100.00"),
            due_now_amount=Decimal("30.00"),
            remaining_amount=Decimal("70.00"),
            booking_policy_snapshot={
                "deposit_type": "FIXED",
                "deposit_value": "30.00",
            },
        )

    @patch("apps.payments.domain.get_payment_intent_provider")
    def test_admin_and_customer_hold_locks_do_not_join_nullable_relations(
        self,
        get_provider,
    ):
        provider = MagicMock()
        provider.create_intent.return_value = ("pi_lock", "secret_lock")
        get_provider.return_value = provider

        admin_result = create_booking_hold_payment_intent(
            tenant=self.tenant,
            hold_id=self.hold.pk,
            provider=Payment.Provider.STRIPE,
        )
        self.assertEqual(admin_result.payment_id, Payment.objects.get().pk)

        # Use a fresh hold for the customer-owned path because the first call
        # linked its payment to the original hold.
        self.hold.payment = None
        self.hold.status = BookingHold.Status.ACTIVE
        self.hold.save(update_fields=["payment", "status"])
        Payment.objects.all().delete()

        customer_result = create_customer_booking_hold_payment_intent(
            tenant=self.tenant,
            customer=self.customer,
            hold_id=self.hold.pk,
            idempotency_key="customer-lock-key",
            provider=Payment.Provider.STRIPE,
        )
        self.assertEqual(customer_result.payment_id, Payment.objects.get().pk)
