# Generated manual migration: add idempotency_key field and conditional unique constraint.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='payment',
            name='idempotency_key',
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddConstraint(
            model_name='payment',
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ('idempotency_key__isnull', False),
                    models.Q(('idempotency_key', ''), _negated=True),
                    _connector='AND',
                ),
                fields=['tenant', 'customer', 'idempotency_key'],
                name='unique_customer_payment_idempotency_key',
            ),
        ),
    ]
