"""Tests for PDF-aligned BookingPolicy model."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase

from apps.bookings.models import BookingPolicy
from apps.tenants.models import Tenant


class BookingPolicyModelTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(
            name="Test Barbershop",
            slug="test-barber",
            legal_name="Test Barbershop LLC",
        )

    def test_create_with_pdf_defaults(self):
        policy = BookingPolicy.objects.create(
            name="Default Policy",
            tenant=self.tenant,
        )

        self.assertEqual(policy.deposit_type, BookingPolicy.DepositType.NONE)
        self.assertEqual(policy.deposit_value, Decimal("0.00"))
        self.assertEqual(policy.cancellation_window_hours, 24)
        self.assertEqual(policy.late_cancel_action, BookingPolicy.Action.NO_FEE)
        self.assertIsNone(policy.late_cancel_fee_type)
        self.assertIsNone(policy.late_cancel_fee_value)
        self.assertEqual(policy.no_show_action, BookingPolicy.Action.NO_FEE)
        self.assertIsNone(policy.no_show_fee_type)
        self.assertIsNone(policy.no_show_fee_value)
        self.assertTrue(policy.allow_reschedule)
        self.assertEqual(policy.reschedule_window_hours, 24)
        self.assertEqual(policy.payment_timeout_minutes, 1440)
        self.assertFalse(policy.is_default)

    def test_str_representation_marks_default(self):
        policy = BookingPolicy.objects.create(
            name="Weekend Rules",
            tenant=self.tenant,
            is_default=True,
        )

        self.assertEqual(
            str(policy),
            "BookingPolicy(Test Barbershop: Weekend Rules (default))",
        )

    def test_unique_name_per_tenant(self):
        BookingPolicy.objects.create(name="Primary", tenant=self.tenant)

        with self.assertRaises(IntegrityError):
            BookingPolicy.objects.create(name="Primary", tenant=self.tenant)

    def test_only_one_default_per_tenant(self):
        BookingPolicy.objects.create(name="Primary", tenant=self.tenant, is_default=True)

        with self.assertRaises(IntegrityError):
            BookingPolicy.objects.create(name="Secondary", tenant=self.tenant, is_default=True)

    def test_none_deposit_requires_zero_value(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Bad None",
            deposit_type=BookingPolicy.DepositType.NONE,
            deposit_value=Decimal("1.00"),
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("deposit_value", ctx.exception.error_dict)

    def test_full_deposit_is_semantic_and_requires_zero_value(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Full Payment",
            deposit_type=BookingPolicy.DepositType.FULL,
            deposit_value=Decimal("0.00"),
        )

        policy.full_clean()

    def test_full_deposit_rejects_non_zero_value(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Bad Full Payment",
            deposit_type=BookingPolicy.DepositType.FULL,
            deposit_value=Decimal("100.00"),
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("deposit_value", ctx.exception.error_dict)

    def test_fixed_deposit_requires_positive_value(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Fixed Deposit",
            deposit_type=BookingPolicy.DepositType.FIXED,
            deposit_value=Decimal("0.00"),
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("deposit_value", ctx.exception.error_dict)

    def test_percentage_deposit_allows_0_to_100(self):
        for value in (Decimal("0.00"), Decimal("50.00"), Decimal("100.00")):
            policy = BookingPolicy(
                tenant=self.tenant,
                name=f"Pct {value}",
                deposit_type=BookingPolicy.DepositType.PERCENTAGE,
                deposit_value=value,
            )
            policy.full_clean()

    def test_percentage_deposit_rejects_over_100(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Bad Pct",
            deposit_type=BookingPolicy.DepositType.PERCENTAGE,
            deposit_value=Decimal("100.01"),
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("deposit_value", ctx.exception.error_dict)

    def test_charge_fee_requires_type_and_value(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Late Fee",
            late_cancel_action=BookingPolicy.Action.CHARGE_FEE,
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("late_cancel_fee_type", ctx.exception.error_dict)
        self.assertIn("late_cancel_fee_value", ctx.exception.error_dict)

    def test_charge_fee_percentage_value_must_be_within_range(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="No Show Fee",
            no_show_action=BookingPolicy.Action.CHARGE_FEE,
            no_show_fee_type=BookingPolicy.FeeType.PERCENTAGE,
            no_show_fee_value=Decimal("101.00"),
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("no_show_fee_value", ctx.exception.error_dict)

    def test_non_charge_fee_requires_empty_fee_fields(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Keep Deposit",
            late_cancel_action=BookingPolicy.Action.KEEP_DEPOSIT,
            late_cancel_fee_type=BookingPolicy.FeeType.FIXED,
            late_cancel_fee_value=Decimal("5.00"),
        )

        with self.assertRaises(ValidationError) as ctx:
            policy.full_clean()

        self.assertIn("late_cancel_fee_type", ctx.exception.error_dict)
        self.assertIn("late_cancel_fee_value", ctx.exception.error_dict)

    def test_charge_fixed_fee_valid(self):
        policy = BookingPolicy(
            tenant=self.tenant,
            name="Valid Fee",
            no_show_action=BookingPolicy.Action.CHARGE_FEE,
            no_show_fee_type=BookingPolicy.FeeType.FIXED,
            no_show_fee_value=Decimal("25.00"),
        )

        policy.full_clean()


class AdminRegistrationTest(TestCase):
    def test_admin_module_imports(self):
        from apps.bookings.admin import BookingPolicyAdmin

        self.assertTrue(BookingPolicyAdmin is not None)
