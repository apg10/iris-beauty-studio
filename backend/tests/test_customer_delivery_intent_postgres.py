"""PostgreSQL-only delivery-intent fencing proofs.

These tests intentionally refuse to claim concurrency coverage on SQLite. Run
with ``--ds=config.settings`` against the project PostgreSQL service.
"""

from datetime import timedelta
from unittest import skipUnless

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.customers.models import CustomerIdentity, MagicLinkDeliveryIntent
from apps.customers.tasks import (
    claim_delivery_intent,
    finalize_delivery_intent,
    recover_expired_delivery_leases,
)
from apps.tenants.models import Tenant


@skipUnless(
    connection.vendor == "postgresql",
    "PostgreSQL-only delivery-intent concurrency proof; run with --ds=config.settings",
)
class MagicLinkDeliveryIntentPostgresTest(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres Intent Shop",
            slug="postgres-intent-shop",
            legal_name="Postgres Intent Shop LLC",
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="pg-intent@example.com",
            magic_link_request_generation=1,
        )
        self.intent = MagicLinkDeliveryIntent.objects.create(
            identity=self.identity, generation=1
        )

    def test_live_lease_is_fenced_from_second_claimant(self):
        first = claim_delivery_intent(self.intent.pk)
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.LEASE)
        second = claim_delivery_intent(self.intent.pk)
        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_expired_lease_with_future_retry_backoff_stays_ineligible(self):
        self.assertIsNotNone(claim_delivery_intent(self.intent.pk))
        future = timezone.now() + timedelta(minutes=5)
        self.intent.refresh_from_db()
        self.intent.lease_expires_at = timezone.now() - timedelta(seconds=1)
        self.intent.retry_after = future
        self.intent.save(update_fields=["lease_expires_at", "retry_after"])

        self.assertEqual(recover_expired_delivery_leases(), 1)
        self.assertIsNone(claim_delivery_intent(self.intent.pk))
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.PENDING)
        self.assertEqual(self.intent.retry_after, future)

    def test_finalization_is_rejected_after_generation_fence(self):
        lease = claim_delivery_intent(self.intent.pk)
        self.identity.magic_link_request_generation = 2
        self.identity.save(update_fields=["magic_link_request_generation", "updated_at"])
        self.assertFalse(finalize_delivery_intent(self.intent.pk, lease))
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.LEASE)
