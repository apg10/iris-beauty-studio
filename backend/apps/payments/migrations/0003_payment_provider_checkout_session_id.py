from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0002_payment_idempotency_key'),
    ]

    operations = [
        migrations.AddField(
            model_name='payment',
            name='provider_checkout_session_id',
            field=models.CharField(blank=True, max_length=255, null=True, unique=True),
        ),
    ]
