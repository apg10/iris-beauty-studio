"""Model tests for TASK-018A Customer foundation."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.accounts.models import User
from apps.customers.models import Customer, CustomerIdentity
from apps.tenants.models import Tenant


class CustomerModelTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Customer Shop",
            slug="customer-shop",
            legal_name="Customer Shop LLC",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="other-shop",
            legal_name="Other Shop LLC",
        )

    def test_guest_customer_and_pdf_defaults(self):
        customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Guest",
            email="guest@example.com",
        )

        self.assertIsNone(customer.user)
        self.assertEqual(customer.total_bookings, 0)
        self.assertEqual(customer.no_show_count, 0)
        self.assertEqual(customer.cancelled_count, 0)
        self.assertEqual(customer.total_spent, Decimal("0.00"))
        self.assertEqual(str(customer), "Guest")

    def test_same_email_and_phone_are_allowed_across_tenants(self):
        first = Customer.objects.create(
            tenant=self.tenant,
            email="shared@example.com",
            phone="555-0100",
        )
        second = Customer.objects.create(
            tenant=self.other_tenant,
            email="shared@example.com",
            phone="555-0100",
        )

        self.assertNotEqual(first.tenant_id, second.tenant_id)

    def test_authenticated_user_is_unique_per_tenant_but_can_cross_tenant(self):
        user = User.objects.create_user(email="member@example.com", password="secret")
        Customer.objects.create(tenant=self.tenant, user=user)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Customer.objects.create(tenant=self.tenant, user=user)

        cross_tenant = Customer.objects.create(tenant=self.other_tenant, user=user)
        self.assertEqual(cross_tenant.user_id, user.pk)

    def test_deleting_user_preserves_guest_profile(self):
        user = User.objects.create_user(email="delete@example.com", password="secret")
        customer = Customer.objects.create(tenant=self.tenant, user=user)

        user.delete()
        customer.refresh_from_db()

        self.assertIsNone(customer.user_id)

    def test_negative_totals_are_rejected_by_model_validation(self):
        customer = Customer(
            tenant=self.tenant,
            total_bookings=-1,
            total_spent=Decimal("-0.01"),
        )

        with self.assertRaises(ValidationError) as context:
            customer.full_clean()

        self.assertTrue(context.exception.error_dict)

    def test_name_falls_back_to_contact_identity(self):
        customer = Customer.objects.create(
            tenant=self.tenant,
            email="fallback@example.com",
        )

        self.assertEqual(str(customer), "fallback@example.com")


class CustomerIdentityCanonicalCustomerTest(TestCase):
    """Tests for CustomerIdentity.canonical_customer field."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Shop A",
            slug="shop-a",
            legal_name="Shop A LLC",
        )
        self.other_tenant = Tenant.objects.create(
            name="Shop B",
            slug="shop-b",
            legal_name="Shop B LLC",
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Alice",
            email="alice@example.com",
        )
        self.other_customer = Customer.objects.create(
            tenant=self.other_tenant,
            first_name="Bob",
            email="bob@example.com",
        )

    def test_same_tenant_canonical_customer_validates_and_persists(self):
        identity = CustomerIdentity(
            tenant=self.tenant,
            normalized_email="alice@example.com",
            canonical_customer=self.customer,
        )
        identity.full_clean()
        identity.save()

        identity.refresh_from_db()
        self.assertEqual(identity.canonical_customer_id, self.customer.pk)

    def test_cross_tenant_canonical_customer_raises_validation_error(self):
        identity = CustomerIdentity(
            tenant=self.tenant,
            normalized_email="cross@example.com",
            canonical_customer=self.other_customer,
        )

        with self.assertRaises(ValidationError) as ctx:
            identity.full_clean()

        self.assertIn("canonical_customer", str(ctx.exception).lower())
