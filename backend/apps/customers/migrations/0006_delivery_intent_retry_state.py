from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0005_magiclinkdeliveryintent"),
    ]

    operations = [
        migrations.AlterConstraint(
            model_name="magiclinkdeliveryintent",
            name="delivery_intent_status_timestamps",
            constraint=models.CheckConstraint(
                condition=(
                    (
                        models.Q(status="PENDING")
                        & models.Q(lease_id__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                        & models.Q(delivered_at__isnull=True)
                    )
                    | (
                        models.Q(status="LEASE")
                        & models.Q(lease_id__isnull=False)
                        & models.Q(lease_expires_at__isnull=False)
                        & models.Q(delivered_at__isnull=True)
                    )
                    | (
                        models.Q(status="DELIVERED")
                        & models.Q(lease_id__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                        & models.Q(retry_after__isnull=True)
                        & models.Q(delivered_at__isnull=False)
                    )
                    | (
                        models.Q(status__in=["SUPERSEDED", "PERMANENT_FAILURE"])
                        & models.Q(lease_id__isnull=True)
                        & models.Q(lease_expires_at__isnull=True)
                        & models.Q(retry_after__isnull=True)
                        & models.Q(delivered_at__isnull=True)
                    )
                ),
                name="delivery_intent_status_timestamps",
            ),
        ),
    ]
