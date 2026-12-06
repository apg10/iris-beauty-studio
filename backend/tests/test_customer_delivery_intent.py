"""Durable Customer magic-link delivery-intent state-machine tests."""

from datetime import timedelta
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from apps.customers.delivery import MagicLinkDeliveryError
from apps.customers.identity import accept_magic_link_request
from apps.customers.models import (
    Customer,
    CustomerIdentity,
    MagicLinkDeliveryIntent,
)
from apps.customers.tasks import (
    MAX_DELIVERY_RETRIES,
    claim_delivery_intent,
    dispatch_magic_link,
    finalize_delivery_intent,
    recover_expired_delivery_leases,
    retry_delivery_intent,
)
from apps.tenants.models import Tenant


class DeliveryIntentStateMachineTest(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Intent Shop", slug="intent-shop", legal_name="Intent Shop LLC"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, email="intent@example.com"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="intent@example.com",
            magic_link_request_generation=1,
        )
        self.intent = MagicLinkDeliveryIntent.objects.create(
            identity=self.identity, generation=1
        )

    def test_active_lease_excludes_second_claimant(self):
        lease = claim_delivery_intent(self.intent.pk)
        self.assertIsNotNone(lease)
        self.assertIsNone(claim_delivery_intent(self.intent.pk))
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.LEASE)
        self.assertEqual(self.intent.attempt_count, 0)

    def test_expired_lease_recovers_and_is_reclaimable(self):
        lease = claim_delivery_intent(self.intent.pk)
        self.intent.refresh_from_db()
        self.intent.lease_expires_at = timezone.now() - timedelta(seconds=1)
        self.intent.retry_after = timezone.now() - timedelta(seconds=1)
        self.intent.save(update_fields=["lease_expires_at", "retry_after"])

        self.assertEqual(recover_expired_delivery_leases(), 1)
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.attempt_count, 0)
        self.assertIsNotNone(claim_delivery_intent(self.intent.pk))
        self.intent.refresh_from_db()
        self.assertNotEqual(lease, self.intent.lease_id)
        self.assertEqual(self.intent.attempt_count, 0)

    def test_fencing_rejects_stale_finalization(self):
        lease = claim_delivery_intent(self.intent.pk)
        self.identity.magic_link_request_generation = 2
        self.identity.save(update_fields=["magic_link_request_generation", "updated_at"])
        self.assertFalse(finalize_delivery_intent(self.intent.pk, lease))
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.LEASE)

    def test_retry_after_is_distinct_from_lease_expiry(self):
        lease = claim_delivery_intent(self.intent.pk)
        before = timezone.now()
        self.assertTrue(retry_delivery_intent(self.intent.pk, lease))
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.PENDING)
        self.assertIsNone(self.intent.lease_expires_at)
        self.assertGreater(self.intent.retry_after, before)
        self.assertEqual(self.intent.attempt_count, 1)

    def test_terminal_states_are_not_claimable_or_finalizable(self):
        now = timezone.now()
        for status, delivered_at in (
            (MagicLinkDeliveryIntent.Status.DELIVERED, now),
            (MagicLinkDeliveryIntent.Status.SUPERSEDED, None),
            (MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE, None),
        ):
            intent = MagicLinkDeliveryIntent.objects.create(
                identity=self.identity,
                generation=100 + intent_count(status),
                status=status,
                delivered_at=delivered_at,
            )
            self.assertIsNone(claim_delivery_intent(intent.pk))
            self.assertFalse(
                finalize_delivery_intent(
                    intent.pk, "00000000-0000-0000-0000-000000000000"
                )
            )

    def test_retry_exhaustion_is_permanent_and_error_is_bounded_code(self):
        lease = claim_delivery_intent(self.intent.pk)
        MagicLinkDeliveryIntent.objects.filter(pk=self.intent.pk).update(
            attempt_count=MAX_DELIVERY_RETRIES
        )
        self.assertTrue(retry_delivery_intent(self.intent.pk, lease))
        self.intent.refresh_from_db()
        self.assertEqual(
            self.intent.status, MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE
        )
        self.assertEqual(
            self.intent.last_error,
            MagicLinkDeliveryIntent.ErrorCode.RETRY_EXHAUSTED,
        )

    def test_acceptance_supersedes_older_intent_and_creates_one_authority(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks, patch(
            "apps.customers.tasks.dispatch_magic_link.delay"
        ) as delay:
            result = accept_magic_link_request(
                email=self.customer.email, tenant_id=self.tenant.pk
            )
        self.assertEqual(result.generation, 2)
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.SUPERSEDED)
        newest = MagicLinkDeliveryIntent.objects.get(generation=2)
        self.assertEqual(len(callbacks), 1)
        with patch("apps.customers.tasks.dispatch_magic_link.delay") as delay:
            callbacks[0]()
            delay.assert_called_once_with(intent_id=newest.pk)

    def test_invalid_last_error_cannot_persist(self):
        with self.assertRaises(IntegrityError):
            MagicLinkDeliveryIntent.objects.create(
                identity=self.identity,
                generation=2,
                last_error="raw provider exception with possible PII",
            )

    @patch("apps.customers.tasks.deliver_magic_link")
    def test_worker_success_finalizes_matching_lease(self, deliver):
        MagicLinkDeliveryIntent.objects.filter(pk=self.intent.pk).update(
            last_error=MagicLinkDeliveryIntent.ErrorCode.DELIVERY_UNAVAILABLE,
            retry_after=timezone.now() - timedelta(seconds=1),
        )
        dispatch_magic_link.run(intent_id=self.intent.pk)
        deliver.assert_called_once()
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.DELIVERED)
        self.assertIsNotNone(self.intent.delivered_at)
        self.assertIsNone(self.intent.last_error)
        self.assertIsNone(self.intent.retry_after)

    @patch(
        "apps.customers.tasks.deliver_magic_link",
        side_effect=MagicLinkDeliveryError("smtp unavailable"),
    )
    def test_worker_retry_persists_fixed_error_code(self, deliver):
        dispatch_magic_link.run(intent_id=self.intent.pk)
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, MagicLinkDeliveryIntent.Status.PENDING)
        self.assertEqual(
            self.intent.last_error,
            MagicLinkDeliveryIntent.ErrorCode.DELIVERY_UNAVAILABLE,
        )
        self.assertIsNotNone(self.intent.retry_after)
        self.assertEqual(self.intent.attempt_count, 1)

    @patch(
        "apps.customers.tasks.deliver_magic_link",
        side_effect=MagicLinkDeliveryError(
            "Magic-link delivery is unavailable.", configuration_error=True
        ),
    )
    def test_worker_classifies_configuration_failure_as_permanent(self, deliver):
        dispatch_magic_link.run(intent_id=self.intent.pk)
        deliver.assert_called_once()
        self.intent.refresh_from_db()
        self.assertEqual(
            self.intent.status, MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE
        )
        self.assertEqual(
            self.intent.last_error,
            MagicLinkDeliveryIntent.ErrorCode.INVALID_DELIVERY_CONFIGURATION,
        )
        self.assertEqual(self.intent.attempt_count, 1)

    def test_terminal_rows_reject_retry_after(self):
        for status, delivered_at in (
            (MagicLinkDeliveryIntent.Status.DELIVERED, timezone.now()),
            (MagicLinkDeliveryIntent.Status.SUPERSEDED, None),
            (MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE, None),
        ):
            intent = MagicLinkDeliveryIntent(
                identity=self.identity,
                generation=200 + intent_count(status),
                status=status,
                delivered_at=delivered_at,
                retry_after=timezone.now() + timedelta(minutes=1),
            )
            with self.assertRaises(IntegrityError), transaction.atomic():
                intent.save()


def intent_count(status):
    return {
        MagicLinkDeliveryIntent.Status.DELIVERED: 1,
        MagicLinkDeliveryIntent.Status.SUPERSEDED: 2,
        MagicLinkDeliveryIntent.Status.PERMANENT_FAILURE: 3,
    }[status]
