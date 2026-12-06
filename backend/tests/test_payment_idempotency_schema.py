"""Focused tests for Payment idempotency_key schema (nullable field + conditional unique).

Exactly two tests:
1. Legacy payment with idempotency_key=None persists.
2. Two payments for the same tenant/customer with the same non-empty key cause IntegrityError.
"""

from decimal import Decimal

from django.db import IntegrityError
from django.test import TestCase, TransactionTestCase

from apps.customers.models import Customer
from apps.payments.models import Payment
from apps.tenants.models import Tenant


class LegacyPaymentWithNullIdempotencyKeyTest(TestCase):
    """Test 1: Legacy payment with idempotency_key=None persists."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Legacy Shop", slug="legacy-shop", legal_name="Legacy Shop LLC"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, first_name="Legacy", email="legacy@example.com"
        )

    def test_legacy_payment_with_null_key_persists(self):
        """A payment with idempotency_key=None (or blank) must save without error."""
        payment = Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=1,
            payment_purpose=Payment.Purpose.DEPOSIT,
            provider=Payment.Provider.MANUAL,
            amount=Decimal("30.00"),
            currency="USD",
            status=Payment.Status.SUCCEEDED,
            idempotency_key=None,
        )

        # Reload from DB to verify it was persisted correctly.
        loaded = Payment.objects.get(pk=payment.pk)
        self.assertIsNone(loaded.idempotency_key)
        self.assertEqual(loaded.tenant_id, self.tenant.pk)
        self.assertEqual(loaded.customer_id, self.customer.pk)


class DuplicateIdempotencyKeyTest(TransactionTestCase):
    """Test 2: Two payments for the same tenant/customer with the same non-empty key cause IntegrityError."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Dup Shop", slug="dup-shop", legal_name="Dup Shop LLC"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, first_name="Dup", email="dup@example.com"
        )

    def test_duplicate_non_empty_key_raises_integrity_error(self):
        """Creating two payments with the same non-empty idempotency_key for the
        same tenant/customer must raise a database IntegrityError."""
        key = "intent-idem-key-abc123"

        # First payment — should succeed.
        Payment.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            context_type=Payment.ContextType.BOOKING,
            context_id=10,
            payment_purpose=Payment.Purpose.FULL_PAYMENT,
            provider=Payment.Provider.STRIPE,
            amount=Decimal("50.00"),
            currency="USD",
            status=Payment.Status.PENDING,
            idempotency_key=key,
        )

        # Second payment with the same key — must fail at DB level.
        with self.assertRaises(IntegrityError):
            Payment.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                context_type=Payment.ContextType.BOOKING,
                context_id=20,
                payment_purpose=Payment.Purpose.REMAINING_BALANCE,
                provider=Payment.Provider.MANUAL,
                amount=Decimal("50.00"),
                currency="USD",
                status=Payment.Status.PENDING,
                idempotency_key=key,
            )
