# Generated migration for PDF-aligned BookingPolicy foundation.

from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("tenants", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="BookingPolicy",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=200)),
                (
                    "deposit_type",
                    models.CharField(
                        choices=[
                            ("NONE", "None"),
                            ("FIXED", "Fixed"),
                            ("PERCENTAGE", "Percentage"),
                            ("FULL", "Full"),
                        ],
                        default="NONE",
                        max_length=20,
                    ),
                ),
                (
                    "deposit_value",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("0.00"),
                        max_digits=10,
                    ),
                ),
                ("cancellation_window_hours", models.PositiveIntegerField(default=24)),
                (
                    "late_cancel_action",
                    models.CharField(
                        choices=[
                            ("NO_FEE", "No fee"),
                            ("KEEP_DEPOSIT", "Keep deposit"),
                            ("CHARGE_FEE", "Charge fee"),
                        ],
                        default="NO_FEE",
                        max_length=20,
                    ),
                ),
                (
                    "late_cancel_fee_type",
                    models.CharField(
                        blank=True,
                        choices=[("FIXED", "Fixed"), ("PERCENTAGE", "Percentage")],
                        max_length=20,
                        null=True,
                    ),
                ),
                (
                    "late_cancel_fee_value",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=10,
                        null=True,
                    ),
                ),
                (
                    "no_show_action",
                    models.CharField(
                        choices=[
                            ("NO_FEE", "No fee"),
                            ("KEEP_DEPOSIT", "Keep deposit"),
                            ("CHARGE_FEE", "Charge fee"),
                        ],
                        default="NO_FEE",
                        max_length=20,
                    ),
                ),
                (
                    "no_show_fee_type",
                    models.CharField(
                        blank=True,
                        choices=[("FIXED", "Fixed"), ("PERCENTAGE", "Percentage")],
                        max_length=20,
                        null=True,
                    ),
                ),
                (
                    "no_show_fee_value",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=10,
                        null=True,
                    ),
                ),
                ("allow_reschedule", models.BooleanField(default=True)),
                ("reschedule_window_hours", models.PositiveIntegerField(default=24)),
                ("payment_timeout_minutes", models.PositiveSmallIntegerField(default=1440)),
                ("is_default", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="booking_policies",
                        to="tenants.tenant",
                    ),
                ),
            ],
            options={
                "ordering": ["-is_default", "name"],
            },
        ),
        migrations.AddConstraint(
            model_name="bookingpolicy",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_default", True)),
                fields=("tenant",),
                name="unique_default_booking_policy_per_tenant",
            ),
        ),
        migrations.AddConstraint(
            model_name="bookingpolicy",
            constraint=models.UniqueConstraint(
                fields=("tenant", "name"),
                name="unique_bookingpolicy_tenant_name",
            ),
        ),
    ]
