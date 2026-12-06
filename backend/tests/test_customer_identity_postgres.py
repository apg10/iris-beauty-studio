"""Real PostgreSQL concurrency verification for Customer magic-link consume.

This module contains regression-sensitive serialization proofs for the
CustomerIdentity lock ordering invariant:

    CustomerIdentity → CustomerMagicLink

All tests use REAL PostgreSQL (zero skips required).
"""

import threading
from queue import Queue
from unittest import skipUnless
from unittest.mock import patch

from django.db import DatabaseError, close_old_connections, connection, transaction
from django.test import TransactionTestCase

from apps.customers import identity as identity_domain
from apps.customers.identity import (
    IdentityError,
    _sha256_hex,
    consume_magic_link,
    issue_magic_link,
)
from apps.customers.models import (
    Customer,
    CustomerIdentity,
    CustomerMagicLink,
    CustomerSession,
    MagicLinkDeliveryIntent,
)
from apps.tenants.models import Tenant

# ---------------------------------------------------------------------------
# TEST 1 — ISSUE-FIRST SERIALIZATION
# ---------------------------------------------------------------------------


@skipUnless(
    connection.vendor == "postgresql",
    "requires PostgreSQL; run with DATABASE_URL and --ds=config.settings",
)
class PostgresIssueFirstSerializationTest(TransactionTestCase):
    """Prove issue-first serialization: when issue completes before consume,
    consume of the old link must be rejected.

    Ordering forced:
    Issue operation runs to completion in the main thread BEFORE consume starts.
    This is a deterministic serialized execution where issue holds the
    CustomerIdentity serialization point first and commits before consume begins.

    Serialization property proved:
    After issue supersedes L1 and creates L2, a subsequent consume(L1) must
    reject because L1.consumed_at IS NOT NULL.

    Why Barrier(2) would NOT be sufficient:
    A Barrier only synchronizes thread start — it does not guarantee issue
    completes before consume begins. With concurrent starts, either thread could
    acquire the lock first, producing non-deterministic ordering. Sequential
    execution guarantees issue-first order.

    Regression sensitivity to d28e52a:
    If the outer transaction in issue_magic_link() were removed (reverting to
    two separate transactions), a CONCURRENT issue-vs-consume race could produce
    the gap that R2C1C identified. This sequential test does not directly detect
    that gap, but it proves the end-state invariant holds: after issue commits,
    L1 is definitively superseded and cannot be consumed. The concurrent tests
    (below) provide regression sensitivity to the gap itself.

    Deadlock check:
    No deadlock possible — only one operation runs at a time in this test.
    """

    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres IssueFirst", slug="pg-issue-first", legal_name="Postgres Issue LLC"
        )
        Customer.objects.create(
            tenant=self.tenant,
            first_name="IssueFirst",
            email="issuefirst@example.com",
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="issuefirst@example.com",
        )
        # Create L1 (unconsumed) before the issue operation.
        self.l1_issued = issue_magic_link("issuefirst@example.com", self.tenant.pk)

    def test_issue_first_then_consume_rejects_old_link(self):
        """Issue completes → then consume(L1) must reject."""
        # Step 1: Issue a new link (L2). This supersedes L1.
        l2_issued = issue_magic_link("issuefirst@example.com", self.tenant.pk)

        # Verify L2 was created and is unconsumed.
        self.assertIsNotNone(l2_issued)
        self.assertEqual(CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).count(), 1)

        # Step 2: Attempt to consume L1 (now superseded).
        with self.assertRaises(IdentityError):
            consume_magic_link(self.l1_issued.token_raw, self.tenant.pk)

        # Prove the serialization invariants.
        # L1 is superseded (consumed_at is not null).
        # We find L1 by matching the token_hash on CustomerMagicLink.
        l1 = CustomerMagicLink.objects.get(
            identity=self.identity,
            token_hash=_sha256_hex(self.l1_issued.token_raw),
        )
        self.assertIsNotNone(l1.consumed_at)

        # Exactly one unconsumed link remains (L2).
        unconsumed = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).count()
        self.assertEqual(unconsumed, 1)

        # No session was created from the rejected L1 consume attempt.
        sessions = CustomerSession.objects.filter(identity=self.identity)
        # Sessions exist only if someone actually consumed a link; L1 was rejected.
        # (L2 was never consumed by this test.)
        self.assertEqual(sessions.count(), 0)


# ---------------------------------------------------------------------------
# TEST 2 — CONSUME-FIRST SERIALIZATION
# ---------------------------------------------------------------------------


@skipUnless(
    connection.vendor == "postgresql",
    "requires PostgreSQL; run with DATABASE_URL and --ds=config.settings",
)
class PostgresConsumeFirstSerializationTest(TransactionTestCase):
    """Prove consume-first serialization: when consume completes before issue,
    both operations succeed legitimately.

    Ordering forced:
    Consume operation runs to completion in the main thread BEFORE issue starts.
    This is a deterministic serialized execution where consume holds the
    CustomerIdentity serialization point first and commits before issue begins.

    Serialization property proved:
    After consume claims L1 and creates a session, a subsequent issue() succeeds
    by creating L2 (superseding no additional links since L1 was already consumed).
    Both operations succeed — this is a valid serialized execution.

    Why Barrier(2) would NOT be sufficient:
    A Barrier only synchronizes thread start — it does not guarantee consume
    completes before issue begins. With concurrent starts, either thread could
    acquire the lock first. Sequential execution guarantees consume-first order.

    Regression sensitivity to d28e52a:
    If the outer transaction in issue_magic_link() were removed (reverting to
    two separate transactions), this sequential test would still pass because
    there is no concurrent race. However, it proves that after L1 is consumed,
    issue() can still proceed correctly — a necessary precondition for the
    concurrent issue-vs-consume tests to validate proper serialization.

    Deadlock check:
    No deadlock possible — only one operation runs at a time in this test.
    """

    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres ConsumeFirst", slug="pg-consume-first", legal_name="Postgres Issue LLC"
        )
        Customer.objects.create(
            tenant=self.tenant,
            first_name="ConsumeFirst",
            email="consumefirst@example.com",
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="consumefirst@example.com",
        )
        # Create L1 (unconsumed) before the consume operation.
        self.l1_issued = issue_magic_link("consumefirst@example.com", self.tenant.pk)

    def test_consume_first_then_issue_succeeds(self):
        """Consume completes → then issue() succeeds and creates L2."""
        # Step 1: Consume L1 (legitimate first consumption).
        consumed = consume_magic_link(self.l1_issued.token_raw, self.tenant.pk)
        self.assertIsNotNone(consumed)

        # Verify exactly one session was created.
        self.assertEqual(CustomerSession.objects.filter(identity=self.identity).count(), 1)

        # Step 2: Issue a new link (L2). L1 is already consumed so nothing to supersede.
        l2_issued = issue_magic_link("consumefirst@example.com", self.tenant.pk)
        self.assertIsNotNone(l2_issued)

        # Prove the serialization invariants.
        # Exactly one unconsumed link remains (L2).
        unconsumed = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).count()
        self.assertEqual(unconsumed, 1)

        # Exactly one session exists (from L1 consumption).
        self.assertEqual(CustomerSession.objects.filter(identity=self.identity).count(), 1)

        # L1 is marked consumed.
        l1 = CustomerMagicLink.objects.get(
            identity=self.identity,
            token_hash=_sha256_hex(self.l1_issued.token_raw),
        )
        self.assertIsNotNone(l1.consumed_at)


# ---------------------------------------------------------------------------
# TEST 3 — ISSUE VS ISSUE
# ---------------------------------------------------------------------------


@skipUnless(
    connection.vendor == "postgresql",
    "requires PostgreSQL; run with DATABASE_URL and --ds=config.settings",
)
class PostgresIssueVsIssueRaceTest(TransactionTestCase):
    """Prove issue-vs-issue serialization: exactly one unconsumed link survives.

    Ordering:
    Two concurrent issue operations for the SAME CustomerIdentity. Either thread
    may acquire the lock first — both are valid. The invariant is that exactly
    one unconsumed link survives regardless of ordering.

    Serialization property proved:
    Both issue operations complete successfully, serialize on the identity lock,
    and exactly one magic link remains unconsumed (the last one to execute).

    Why Barrier(2) is sufficient here:
    Both threads perform the same operation (issue), so the test does not need to
    force a specific ordering — the invariant is that exactly-one-survives
    regardless of which thread acquires the lock first.

    Regression sensitivity to d28e52a:
    If the select_for_update() on CustomerIdentity in issue_magic_link_for_identity()
    were removed, both threads could read no unconsumed links and both would insert
    a new link — resulting in TWO unconsumed links. The assertion below requires
    exactly-one-unconsumed, which would fail under that regression.

    Deadlock check:
    Two concurrent issue operations on the same identity serialize naturally;
    no deadlock can occur because lock ordering is consistent (CustomerIdentity
    → CustomerMagicLink in both paths).
    """

    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres IssueVsIssue", slug="pg-issue-issue", legal_name="Postgres Issue LLC"
        )
        Customer.objects.create(
            tenant=self.tenant,
            first_name="IssueVsIssue",
            email="issueissue@example.com",
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="issueissue@example.com",
        )

    def test_issue_vs_issue_race_latest_wins(self):
        barrier = threading.Barrier(2)
        outcomes: Queue[str] = Queue()

        def do_issue():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                result = issue_magic_link("issueissue@example.com", self.tenant.pk)
                outcomes.put(("success", result.identity_id, result.token_raw))
            except IdentityError:
                outcomes.put(("rejected", None, None))
            except Exception as exc:  # noqa: BLE001
                outcomes.put((f"error:{type(exc).__name__}", None, None))
            finally:
                close_old_connections()

        workers = [threading.Thread(target=do_issue) for _ in range(2)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(timeout=15)

        self.assertFalse(any(w.is_alive() for w in workers))

        results = [outcomes.get_nowait() for _ in range(2)]

        # Both must succeed (issuing is idempotent).
        for r in results:
            self.assertTrue(r[0] == "success", f"Both issues must succeed; got {r}")

        # Exactly one unconsumed link for this identity.
        unconsumed = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).count()
        self.assertEqual(unconsumed, 1,
                         f"Exactly one unconsumed link must survive; found {unconsumed}")

        # All other links for this identity must be consumed.
        total_links = CustomerMagicLink.objects.filter(identity=self.identity).count()
        consumed = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=False
        ).count()
        self.assertEqual(consumed, total_links - 1,
                         f"All {total_links - 1} older links must be consumed")


# ---------------------------------------------------------------------------
# TEST 4 — EXISTING DUPLICATE CONSUME (RETAINED)
# ---------------------------------------------------------------------------


@skipUnless(
    connection.vendor == "postgresql",
    "requires PostgreSQL; run with DATABASE_URL and --ds=config.settings",
)
class PostgresConcurrentMagicLinkConsumeTest(TransactionTestCase):
    """Two PostgreSQL connections may consume one code only once.

    Serialization property proved:
    Exactly one successful consumption of the same link under concurrent access.

    Why Barrier(2) is sufficient here:
    Both threads perform the same operation (consume) on the same row, so the
    test does not need to force a specific ordering — the invariant is that
    exactly-one-wins regardless of which thread acquires the lock first.

    Regression sensitivity to d28e52a:
    If the select_for_update() on CustomerIdentity in consume_magic_link() were
    removed, both threads could read L1 as unconsumed and both would create
    sessions (or both would update consumed_at without mutual exclusion).
    The assertion below requires exactly-one-success + one session, which would
    fail under that regression.

    Deadlock check:
    Two concurrent consume operations on the same identity serialize naturally;
    no deadlock can occur because lock ordering is consistent (CustomerIdentity
    → CustomerMagicLink in both paths).
    """

    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres Consume", slug="pg-consume", legal_name="Postgres Consume LLC"
        )
        Customer.objects.create(
            tenant=self.tenant,
            first_name="Concurrent",
            email="concurrent@example.com",
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="concurrent@example.com",
        )
        self.issued = issue_magic_link("concurrent@example.com", self.tenant.pk)

    def test_concurrent_duplicate_consume_creates_exactly_one_session(self):
        barrier = threading.Barrier(2)
        outcomes: Queue[str] = Queue()

        def consume_once():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                consume_magic_link(self.issued.token_raw, self.tenant.pk)
            except IdentityError:
                outcomes.put("rejected")
            except Exception as exc:  # noqa: BLE001 - surface unexpected worker failure
                outcomes.put(f"error:{type(exc).__name__}")
            else:
                outcomes.put("success")
            finally:
                close_old_connections()

        workers = [threading.Thread(target=consume_once) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=15)

        self.assertFalse(any(worker.is_alive() for worker in workers))
        results = sorted(outcomes.get_nowait() for _ in range(2))
        self.assertEqual(results, ["rejected", "success"])
        self.assertEqual(CustomerSession.objects.filter(identity=self.identity).count(), 1)


# ---------------------------------------------------------------------------
# TEST 5 — CONTINUOUS TRANSACTION REGRESSION PROOF (R2C1F)
# ---------------------------------------------------------------------------


@skipUnless(
    connection.vendor == "postgresql",
    "requires PostgreSQL; run with DATABASE_URL and --ds=config.settings",
)
class PostgresIssueContinuousTransactionTest(TransactionTestCase):
    """Prove that issue_magic_link() holds the CustomerIdentity row lock
    continuously from identity resolution through link supersession.

    Design:
        Thread A (probe thread): attempts to acquire SELECT FOR UPDATE on the
            same CustomerIdentity row using nowait=True on a SEPARATE database
            connection. This forces an independent PostgreSQL connection with
            its own transaction and lock attempt.
        Thread B (issue thread): calls issue_magic_link() which internally
            acquires the CustomerIdentity lock via resolve_magic_link_identity().

    Synchronization:
        The test-side wrapper signals when the issue thread reaches the helper
        boundary after real identity resolution. Only then does the probe make
        its nowait lock attempt; the issue thread resumes with the real helper
        after that attempt completes.

    Why this detects the gap fixed by d28e52a:
        Without d28e52a's outer transaction:
            - resolve_magic_link_identity() commits TXN 1 and releases the lock
            - The probe thread can acquire the lock during the gap
            - The probe succeeds → test FAILS (gap detected)

        With d28e52a's outer transaction:
            - The outer transaction keeps the lock open through savepoints
            - The probe's NOWAIT attempt raises DatabaseError
            - The real issue completes after the test releases it → test PASSES

    Why Barrier(2) alone is NOT sufficient:
        A Barrier only synchronizes start timing. This test uses nowait=True
        which provides immediate feedback on lock availability — if the lock
        is released during a gap, the probe SUCCEEDS (which is the failure
        condition). If the lock is held continuously, the probe FAILS with
        an error (which is the expected success condition).

    Regression sensitivity to d28e52a:
        This test directly probes the specific defect that R2C1C identified:
        the transaction gap between resolve and issue. It does not rely on
        observing final state — it observes lock availability during execution.

    Deadlock check:
        The probe uses nowait=True so it never blocks indefinitely. If the
        lock is held, it fails immediately with a PostgreSQL error (which is
        expected and handled). No deadlock can occur.

    Independent connections:
        The probe thread opens its own database connection via Django's
        connection handling (close_old_connections() ensures a fresh conn),
        which maps to a separate PostgreSQL backend process with independent
        lock state. This is NOT the same connection as the issue thread.
    """

    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres ContinuousTx", slug="pg-continuous-tx", legal_name="Postgres LLC"
        )
        Customer.objects.create(
            tenant=self.tenant,
            first_name="ContinuousTx",
            email="continuoustx@example.com",
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="continuoustx@example.com",
        )

    def test_issue_holds_identity_lock_continuously(self):
        """Probe after resolve cannot acquire the lock before real issuance runs.

        The wrapper is test-side synchronization only. It calls the real helper
        after the probe and does not change transaction or lock behavior.
        """
        issue_paused = threading.Event()
        allow_issue_to_continue = threading.Event()
        issue_result = []
        probe_result = []
        original_issue_helper = identity_domain.issue_magic_link_for_identity

        def paused_real_issue_helper(*args, **kwargs):
            issue_paused.set()
            if not allow_issue_to_continue.wait(timeout=10):
                raise TimeoutError("test did not release paused issue helper")
            return original_issue_helper(*args, **kwargs)

        def run_issue():
            close_old_connections()
            try:
                with patch(
                    "apps.customers.identity.issue_magic_link_for_identity",
                    side_effect=paused_real_issue_helper,
                ):
                    issue_result.append(
                        issue_magic_link("continuoustx@example.com", self.tenant.pk)
                    )
            finally:
                close_old_connections()

        def probe_lock():
            close_old_connections()
            try:
                with transaction.atomic():
                    CustomerIdentity.objects.select_for_update(nowait=True).filter(
                        pk=self.identity.pk,
                        tenant_id=self.tenant.pk,
                    ).first()
            except DatabaseError:
                probe_result.append("blocked")
            else:
                probe_result.append("acquired")
            finally:
                close_old_connections()

        issue_thread = threading.Thread(target=run_issue)
        issue_thread.start()
        self.assertTrue(issue_paused.wait(timeout=10), "issue never reached helper boundary")

        probe_thread = threading.Thread(target=probe_lock)
        probe_thread.start()
        probe_thread.join(timeout=10)
        self.assertFalse(probe_thread.is_alive(), "probe thread did not complete")
        self.assertEqual(probe_result, ["blocked"])

        allow_issue_to_continue.set()
        issue_thread.join(timeout=10)
        self.assertFalse(issue_thread.is_alive(), "issue thread did not complete")
        self.assertEqual(len(issue_result), 1)


# ---------------------------------------------------------------------------
# TEST 6 — FIRST-IDENTITY ACCEPTANCE CONCURRENCY (R2D2A3)
# ---------------------------------------------------------------------------


@skipUnless(
    connection.vendor == "postgresql",
    "requires PostgreSQL; run with DATABASE_URL and --ds=config.settings",
)
class PostgresFirstIdentityAcceptanceConcurrencyTest(TransactionTestCase):
    """Prove first-identity acceptance serialization for accept_magic_link_request().

    Starting state:
        - One active Tenant
        - One legitimate Customer in that tenant (email: "firstid@example.com")
        - NO CustomerIdentity row for that email
        - No magic-link generation state

    Concurrent operations:
        Two independent threads call accept_magic_link_request(email="firstid@example.com", tenant_id=<same>)
        simultaneously via threading.Barrier(2).

    Serialization property proved:
        Exactly one CustomerIdentity is created and generations are {1, 2}.

    Why Barrier(2) is sufficient here:
        Both threads call the same function for the same tenant+email with no
        pre-existing identity. The test does not need to force a specific ordering —
        the invariant is that exactly-one-identity + generations {1,2} regardless
        of which thread creates first.

    Regression sensitivity:
        If the Customer SELECT FOR UPDATE lock before creation (R2D2A2F fix) were
        removed, both threads could observe no identity and no locked customer,
        both create a CustomerIdentity, and generations would not be {1,2}.
        This test would detect that race.

    Deadlock check:
        Two concurrent accept operations on the same tenant+email serialize on
        the Customer row lock → CustomerIdentity row lock. No deadlock can occur.
    """

    reset_sequences = True

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Postgres FirstIdAccept", slug="pg-firstid-accept", legal_name="Postgres LLC"
        )
        Customer.objects.create(
            tenant=self.tenant,
            first_name="FirstId",
            email="firstid@example.com",
        )
        # Explicitly verify zero identities before concurrency begins.
        self.assertEqual(
            CustomerIdentity.objects.filter(
                tenant=self.tenant, normalized_email="firstid@example.com"
            ).count(),
            0,
            "Starting state must have zero CustomerIdentity rows",
        )

    def test_concurrent_first_identity_acceptance_produces_generation_1_and_2(self):
        barrier = threading.Barrier(2)
        outcomes: Queue[str] = Queue()

        def accept_once():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                result = identity_domain.accept_magic_link_request(
                    email="firstid@example.com",
                    tenant_id=self.tenant.pk,
                )
                outcomes.put(("success", result.identity_id, result.generation))
            except IdentityError:
                outcomes.put(("rejected", None, None))
            except Exception as exc:  # noqa: BLE001 - surface unexpected worker failure
                outcomes.put((f"error:{type(exc).__name__}", None, None))
            finally:
                close_old_connections()

        with patch("apps.customers.tasks.dispatch_magic_link.delay") as publish:
            workers = [threading.Thread(target=accept_once) for _ in range(2)]
            for w in workers:
                w.start()
            for w in workers:
                w.join(timeout=15)

        self.assertFalse(any(w.is_alive() for w in workers))

        results = sorted(outcomes.get_nowait() for _ in range(2))

        # Both must succeed (Customer exists; identity will be created).
        for r in results:
            self.assertTrue(
                r[0] == "success",
                f"Both accepts must succeed without exceptions; got {r}",
            )

        # Exactly ONE CustomerIdentity exists for this tenant+email.
        count = CustomerIdentity.objects.filter(
            tenant=self.tenant, normalized_email="firstid@example.com"
        ).count()
        self.assertEqual(count, 1, f"Exactly one CustomerIdentity must exist; found {count}")

        # Both returned the SAME identity_id.
        identity_ids = {r[1] for r in results}
        self.assertEqual(identity_ids, {results[0][1]}, "Both must return the same identity_id")

        # Returned generations are exactly {1, 2}.
        generations = {r[2] for r in results}
        self.assertEqual(generations, {1, 2}, f"Returned generations must be {{1, 2}}; got {generations}")

        # Persisted generation == 2.
        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email="firstid@example.com"
        )
        self.assertEqual(identity.magic_link_request_generation, 2)

        intents = list(
            MagicLinkDeliveryIntent.objects.filter(identity=identity).order_by(
                "generation"
            )
        )
        self.assertEqual([intent.generation for intent in intents], [1, 2])
        self.assertEqual(
            intents[0].status, MagicLinkDeliveryIntent.Status.SUPERSEDED
        )
        self.assertEqual(intents[1].status, MagicLinkDeliveryIntent.Status.PENDING)
        self.assertEqual(publish.call_count, 2)
        self.assertTrue(
            all(set(call.kwargs) == {"intent_id"} for call in publish.call_args_list)
        )

        # Even when the latest publication executes before the older one, only
        # generation 2 can issue the authoritative token.
        from apps.customers.tasks import dispatch_magic_link

        with patch("apps.customers.tasks.deliver_magic_link") as deliver:
            dispatch_magic_link.run(intent_id=intents[1].pk)
            dispatch_magic_link.run(intent_id=intents[0].pk)

        intents[0].refresh_from_db()
        intents[1].refresh_from_db()
        self.assertEqual(
            intents[0].status, MagicLinkDeliveryIntent.Status.SUPERSEDED
        )
        self.assertEqual(intents[1].status, MagicLinkDeliveryIntent.Status.DELIVERED)
        self.assertEqual(deliver.call_count, 1)
