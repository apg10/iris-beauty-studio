import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0003_payment_provider_checkout_session_id"),
        ("bookings", "0010_bookinghold_quote_buffers"),
    ]

    operations = [
        migrations.CreateModel(
            name="ReconciliationCase",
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
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("REFUND_INITIATED", "Refund initiated"),
                            ("REFUND_SUCCEEDED", "Refund succeeded"),
                            ("REFUND_FAILED", "Refund failed"),
                            ("MANUAL_REVIEW", "Manual review"),
                            ("RESOLVED", "Resolved"),
                        ],
                        default="PENDING",
                        max_length=20,
                    ),
                ),
                (
                    "decision",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("REFUND", "Refund"),
                            ("CREDIT", "Store credit"),
                            ("MANUAL_REVIEW", "Manual review"),
                        ],
                        max_length=20,
                        null=True,
                    ),
                ),
                ("reason", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("resolved_at", models.DateTimeField(blank=True, null=True)),
                (
                    "hold",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="reconciliation_cases",
                        to="bookings.bookinghold",
                    ),
                ),
                (
                    "payment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="reconciliation_cases",
                        to="payments.payment",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "id"],
            },
        ),
        migrations.CreateModel(
            name="RefundIntent",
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
                (
                    "provider_refund_id",
                    models.CharField(blank=True, max_length=255, null=True),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("currency", models.CharField(max_length=3)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("SUCCEEDED", "Succeeded"),
                            ("FAILED", "Failed"),
                        ],
                        default="PENDING",
                        max_length=20,
                    ),
                ),
                ("error_message", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "payment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="refund_intents",
                        to="payments.payment",
                    ),
                ),
                (
                    "reconciliation_case",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="refund_intents",
                        to="payments.reconciliationcase",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "id"],
            },
        ),
        migrations.AddIndex(
            model_name="reconciliationcase",
            index=models.Index(
                fields=["status", "created_at"],
                name="payments_re_status_33e2e4_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="reconciliationcase",
            index=models.Index(
                fields=["payment", "status"],
                name="payments_re_payment_6a0463_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="refundintent",
            index=models.Index(
                fields=["reconciliation_case", "status"],
                name="payments_re_reconci_74b307_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="refundintent",
            constraint=models.CheckConstraint(
                condition=models.Q(amount__gte=0),
                name="refund_intent_non_negative_amount",
            ),
        ),
        migrations.AddConstraint(
            model_name="refundintent",
            constraint=models.UniqueConstraint(
                condition=models.Q(provider_refund_id__isnull=False)
                & ~models.Q(provider_refund_id=""),
                fields=("provider_refund_id",),
                name="unique_refund_intent_provider_refund_id",
            ),
        ),
    ]
