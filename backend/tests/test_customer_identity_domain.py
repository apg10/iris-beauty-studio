"""Domain tests for TASK-CUSTOMER-IDENTITY-010C — Option B identity foundation.

Covers tenant-scoped CustomerIdentity, explicit historical associations,
one-time opaque magic-link codes, and revocable/rotatable opaque sessions.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.customers.identity import (
    CustomerProfileUnresolvedError,
    IdentityError,
    MagicLinkRequestAccepted,
    accept_magic_link_request,
    consume_magic_link,
    issue_magic_link,
    issue_magic_link_for_identity_with_generation,
    resolve_canonical_customer,
    rotate_session,
)
from apps.customers.models import (
    Customer,
    CustomerIdentity,
    CustomerIdentityLink,
    CustomerMagicLink,
    CustomerSession,
    MagicLinkDeliveryIntent,
)
from apps.tenants.models import Tenant

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _make_tenant(slug: str = "shop") -> Tenant:
    return Tenant.objects.create(
        name=f"Shop {slug}",
        slug=slug,
        legal_name=f"Shop {slug} LLC",
    )


# ---------------------------------------------------------------------------
# Model constraint tests
# ---------------------------------------------------------------------------

class CustomerIdentityModelTest(TestCase):
    """Tests for CustomerIdentity model constraints and uniqueness."""

    def setUp(self):
        self.tenant = _make_tenant("uni")

    def test_unique_tenant_email_constraint(self):
        CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="alice@example.com",
        )
        # The constraint is on the normalized_email field directly (not via a domain function),
        # so case-sensitive comparison applies at DB level. However, the unique constraint
        # covers exact matches. Test with exact same string to confirm constraint fires.
        with self.assertRaises(IntegrityError):
            CustomerIdentity.objects.create(
                tenant=self.tenant,
                normalized_email="alice@example.com",  # exact duplicate
            )

    def test_same_email_across_tenants_is_allowed(self):
        other = _make_tenant("other-uni")
        CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="shared@example.com",
        )
        second = CustomerIdentity.objects.create(
            tenant=other,
            normalized_email="shared@example.com",
        )
        self.assertIsNotNone(second.pk)

    def test_normalized_email_is_canonicalized_before_unique_constraint(self):
        CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="Alice@Example.COM ",
        )
        with self.assertRaises(IntegrityError):
            CustomerIdentity.objects.create(
                tenant=self.tenant,
                normalized_email="alice@example.com",
            )

    def test_verified_at_is_nullable(self):
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="unverified@example.com",
        )
        self.assertIsNone(identity.verified_at)

    def test_str_representation(self):
        identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="str@example.com",
        )
        self.assertEqual(str(identity), f"Identity({identity.tenant_id} / str@example.com)")


class CustomerMagicLinkModelTest(TestCase):
    """Tests for CustomerMagicLink model constraints."""

    def setUp(self):
        self.tenant = _make_tenant("ml")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="ml@example.com",
        )

    def test_unique_token_hash_constraint(self):
        token = "unique-token-1"
        CustomerMagicLink.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex(token),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        with self.assertRaises(IntegrityError):
            CustomerMagicLink.objects.create(
                identity=self.identity,
                token_hash=_sha256_hex(token),
                expires_at=timezone.now() + timedelta(hours=1),
            )

    def test_consumed_at_is_nullable(self):
        link = CustomerMagicLink.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex("fresh-token"),
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.assertIsNone(link.consumed_at)


class CustomerSessionModelTest(TestCase):
    """Tests for CustomerSession model constraints."""

    def setUp(self):
        self.tenant = _make_tenant("sess")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="sess@example.com",
        )

    def test_unique_token_hash_constraint(self):
        token = "session-token-1"
        CustomerSession.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex(token),
            expires_at=timezone.now() + timedelta(days=30),
        )
        with self.assertRaises(IntegrityError):
            CustomerSession.objects.create(
                identity=self.identity,
                token_hash=_sha256_hex(token),
                expires_at=timezone.now() + timedelta(days=30),
            )

    def test_revoked_at_is_nullable(self):
        sess = CustomerSession.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex("active-session"),
            expires_at=timezone.now() + timedelta(days=30),
        )
        self.assertIsNone(sess.revoked_at)


class CustomerIdentityLinkModelTest(TestCase):
    """Tests for CustomerIdentityLink model constraints."""

    def setUp(self):
        self.tenant = _make_tenant("link")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="link@example.com",
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            email="link@example.com",
        )

    def test_unique_identity_customer_pair(self):
        CustomerIdentityLink.objects.create(
            identity=self.identity,
            customer=self.customer,
        )
        with self.assertRaises(IntegrityError):
            CustomerIdentityLink.objects.create(
                identity=self.identity,
                customer=self.customer,
            )


# ---------------------------------------------------------------------------
# Magic-link issuance tests
# ---------------------------------------------------------------------------

class IssueMagicLinkTest(TestCase):
    """Tests for issue_magic_link domain function."""

    def setUp(self):
        self.tenant = _make_tenant("issue")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="issuer@example.com",
        )

    def test_known_email_issues_code_and_returns_raw_token(self):
        result = issue_magic_link("ISSUER@EXAMPLE.COM", self.tenant.pk)
        self.assertEqual(result.identity_id, self.identity.pk)
        self.assertTrue(len(result.token_raw) > 30)
        # Only hash is persisted.
        self.assertEqual(
            CustomerMagicLink.objects.filter(identity=self.identity).count(), 1
        )
        persisted = CustomerMagicLink.objects.first()
        self.assertNotEqual(persisted.token_hash, result.token_raw)

    def test_unknown_email_raises_and_reveals_nothing(self):
        with self.assertRaises(IdentityError) as ctx:
            issue_magic_link("ghost@nonexistent.com", self.tenant.pk)
        self.assertIn("verification code", str(ctx.exception).lower())
        # No identity or magic-link row is created.
        self.assertEqual(CustomerIdentity.objects.count(), 1)
        self.assertEqual(CustomerMagicLink.objects.count(), 0)

    def test_existing_guest_customer_creates_unverified_identity_before_issue(self):
        CustomerIdentity.objects.all().delete()
        Customer.objects.create(tenant=self.tenant, email="guest@example.com")

        result = issue_magic_link("GUEST@example.com", self.tenant.pk)

        identity = CustomerIdentity.objects.get(
            tenant=self.tenant,
            normalized_email="guest@example.com",
        )
        self.assertEqual(result.identity_id, identity.pk)
        self.assertIsNone(identity.verified_at)
        self.assertFalse(CustomerIdentityLink.objects.filter(identity=identity).exists())

    def test_unknown_email_on_different_tenant_also_raises(self):
        other = _make_tenant("issue-other")
        with self.assertRaises(IdentityError):
            issue_magic_link("issuer@example.com", other.pk)

    def test_only_hashes_persist_no_raw_token(self):
        result = issue_magic_link("issuer@example.com", self.tenant.pk)
        ml = CustomerMagicLink.objects.get(identity=self.identity)
        self.assertEqual(ml.token_hash, _sha256_hex(result.token_raw))
        # Verify no field on any model stores the raw token.
        for field in ml._meta.fields:
            value = getattr(ml, field.name)
            if isinstance(value, str):
                self.assertNotIn(result.token_raw[:10], value)


# ---------------------------------------------------------------------------
# Magic-link consumption tests
# ---------------------------------------------------------------------------

class ConsumeMagicLinkTest(TransactionTestCase):
    """Tests for consume_magic_link domain function."""

    def setUp(self):
        self.tenant = _make_tenant("consume")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="consumer@example.com",
        )

    def _issue_and_consume(self):
        result = issue_magic_link("consumer@example.com", self.tenant.pk)
        return result

    def test_successful_consume_marks_code_consumed_and_verifies_identity(self):
        result = self._issue_and_consume()
        consumed = consume_magic_link(result.token_raw, self.tenant.pk)
        self.assertEqual(consumed.identity_id, self.identity.pk)
        ml = CustomerMagicLink.objects.get(pk=CustomerMagicLink.objects.first().pk)
        self.assertIsNotNone(ml.consumed_at)
        self.identity.refresh_from_db()
        self.assertIsNotNone(self.identity.verified_at)

    def test_expired_code_fails(self):
        result = self._issue_and_consume()
        ml = CustomerMagicLink.objects.first()
        ml.expires_at = timezone.now() - timedelta(seconds=10)
        ml.save(update_fields=["expires_at"])
        with self.assertRaises(IdentityError) as ctx:
            consume_magic_link(result.token_raw, self.tenant.pk)
        self.assertEqual(str(ctx.exception), "Invalid or expired verification code.")

    def test_duplicate_consume_allows_only_one_session(self):
        result = self._issue_and_consume()
        consume_magic_link(result.token_raw, self.tenant.pk)
        with self.assertRaises(IdentityError) as ctx:
            consume_magic_link(result.token_raw, self.tenant.pk)
        self.assertEqual(str(ctx.exception), "Invalid or expired verification code.")
        # Exactly one session row exists.
        self.assertEqual(
            CustomerSession.objects.filter(identity=self.identity).count(), 1
        )

    def test_new_consume_revokes_prior_active_sessions(self):
        result = self._issue_and_consume()
        _first = consume_magic_link(result.token_raw, self.tenant.pk)
        # Issue and consume again.
        _result2 = issue_magic_link("consumer@example.com", self.tenant.pk)
        _second = consume_magic_link(_result2.token_raw, self.tenant.pk)
        # Prior session is revoked.
        all_sessions = list(
            CustomerSession.objects.filter(identity=self.identity).order_by("pk")
        )
        self.assertEqual(len(all_sessions), 2)
        self.assertIsNotNone(all_sessions[0].revoked_at)
        self.assertIsNone(all_sessions[1].revoked_at)
        self.assertLessEqual(
            all_sessions[1].expires_at,
            timezone.now() + timedelta(hours=24, seconds=1),
        )

    def test_consume_links_same_tenant_customers_with_matching_email(self):
        # Create historical Customer records with the same email.
        Customer.objects.create(tenant=self.tenant, email="consumer@example.com")
        Customer.objects.create(tenant=self.tenant, email="Consumer@Example.Com")

        result = self._issue_and_consume()
        consume_magic_link(result.token_raw, self.tenant.pk)

        linked_ids = set(
            CustomerIdentityLink.objects.filter(identity=self.identity)
            .values_list("customer_id", flat=True)
        )
        matching_customers = Customer.objects.filter(
            tenant=self.tenant,
            email__iexact="consumer@example.com",
        ).values_list("pk", flat=True)
        self.assertEqual(linked_ids, set(matching_customers))

    def test_multiple_historical_guests_linked_after_consume(self):
        for i in range(5):
            Customer.objects.create(
                tenant=self.tenant,
                email=f"consumer{i}@example.com",  # different emails
            )
        # Now create several with the *same* verified email.
        for i in range(3):
            Customer.objects.create(
                tenant=self.tenant,
                email="multi@example.com",
            )

        multi_identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="multi@example.com",
        )
        result = issue_magic_link("MULTI@EXAMPLE.COM", self.tenant.pk)
        consume_magic_link(result.token_raw, self.tenant.pk)

        linked_count = CustomerIdentityLink.objects.filter(identity=multi_identity).count()
        self.assertEqual(linked_count, 3)

    def test_no_cross_tenant_association(self):
        # Setup: identity in tenant A, customer in tenant B (different).
        primary = _make_tenant("ct-primary")
        cross = _make_tenant("ct-cross")

        primary_identity = CustomerIdentity.objects.create(
            tenant=primary,
            normalized_email="cross@example.com",
        )
        # A customer with the same email but in a DIFFERENT tenant.
        cross_customer = Customer.objects.create(
            tenant=cross,
            email="cross@example.com",
        )

        result = issue_magic_link("cross@example.com", primary.pk)
        consume_magic_link(result.token_raw, primary.pk)

        # No link created for the cross-tenant customer.
        self.assertEqual(
            CustomerIdentityLink.objects.filter(
                identity=primary_identity, customer=cross_customer
            ).count(),
            0,
        )

    def test_unknown_code_raises_generic_error(self):
        with self.assertRaises(IdentityError) as ctx:
            consume_magic_link("totally-invalid-code", self.tenant.pk)
        self.assertEqual(str(ctx.exception), "Invalid or expired verification code.")

    def test_other_tenant_cannot_consume_a_valid_code(self):
        result = self._issue_and_consume()
        other = _make_tenant("consume-other")

        with self.assertRaises(IdentityError) as ctx:
            consume_magic_link(result.token_raw, other.pk)

        self.assertEqual(str(ctx.exception), "Invalid or expired verification code.")
        self.assertIsNone(CustomerMagicLink.objects.first().consumed_at)
        self.assertFalse(CustomerSession.objects.exists())


# ---------------------------------------------------------------------------
# Session rotation tests
# ---------------------------------------------------------------------------

class RotateSessionTest(TransactionTestCase):
    """Tests for rotate_session domain function."""

    def setUp(self):
        self.tenant = _make_tenant("rotate")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="rotator@example.com",
        )

    def test_rotation_issues_new_token_and_revokes_prior(self):
        # Create an initial active session.
        prior_raw = "prior-session-token"
        CustomerSession.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex(prior_raw),
            expires_at=timezone.now() + timedelta(days=30),
        )

        new_token = rotate_session(self.identity.pk, self.tenant.pk)
        self.assertNotEqual(new_token, prior_raw)
        self.assertTrue(len(new_token) > 30)

        sessions = list(
            CustomerSession.objects.filter(identity=self.identity).order_by("pk")
        )
        self.assertEqual(len(sessions), 2)
        self.assertIsNotNone(sessions[0].revoked_at)
        self.assertIsNone(sessions[1].revoked_at)

    def test_rotation_invalid_identity_raises(self):
        with self.assertRaises(IdentityError):
            rotate_session(99999, self.tenant.pk)


# ---------------------------------------------------------------------------
# IdentityLink cross-tenant rejection tests
# ---------------------------------------------------------------------------

class CrossTenantLinkTest(TestCase):
    """Tests that cross-tenant CustomerIdentityLink is rejected."""

    def setUp(self):
        self.tenant = _make_tenant("ct")
        self.other = _make_tenant("ct-other")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="ct@example.com",
        )
        self.other_customer = Customer.objects.create(
            tenant=self.other,
            email="ct@example.com",
        )

    def test_cross_tenant_link_rejected_by_domain(self):
        """The consume_magic_link domain function must never link cross-tenant."""
        # Even if a customer with the same email exists in another tenant,
        # it should not be linked.
        result = issue_magic_link("CT@EXAMPLE.COM", self.tenant.pk)
        consume_magic_link(result.token_raw, self.tenant.pk)

        # No link to the other-tenant customer.
        self.assertEqual(
            CustomerIdentityLink.objects.filter(
                identity=self.identity, customer=self.other_customer
            ).count(),
            0,
        )

    def test_direct_cross_tenant_link_is_rejected(self):
        link = CustomerIdentityLink(
            identity=self.identity,
            customer=self.other_customer,
        )
        with self.assertRaises(ValidationError):
            link.save()


# ---------------------------------------------------------------------------
# Raw token never persisted tests
# ---------------------------------------------------------------------------

class RawTokenNotPersistedTest(TestCase):
    """Ensure raw magic-link and session tokens are never stored in DB."""

    def setUp(self):
        self.tenant = _make_tenant("persist")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="persist@example.com",
        )

    def test_raw_magic_token_not_in_any_model_field(self):
        result = issue_magic_link("persist@example.com", self.tenant.pk)
        ml = CustomerMagicLink.objects.first()
        for field in ml._meta.fields:
            value = getattr(ml, field.name)
            if isinstance(value, str):
                self.assertNotIn(result.token_raw, value)

    def test_raw_session_token_not_in_any_model_field(self):
        result = issue_magic_link("persist@example.com", self.tenant.pk)
        consumed = consume_magic_link(result.token_raw, self.tenant.pk)
        sess = CustomerSession.objects.first()
        for field in sess._meta.fields:
            value = getattr(sess, field.name)
            if isinstance(value, str):
                self.assertNotIn(consumed.session_token_raw, value)


# ---------------------------------------------------------------------------
# Remediation C: Link supersession domain tests
# ---------------------------------------------------------------------------

class LinkSupersessionDomainTest(TransactionTestCase):
    """Tests for Remediation C — link supersession at the domain level."""

    def setUp(self):
        self.tenant = _make_tenant("super")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="supersede@example.com",
        )

    def test_issue_new_link_supersedes_older_outstanding(self):
        """Issuing a second link must mark the first as consumed."""
        issue_magic_link("supersede@example.com", self.tenant.pk)
        # A's link should be active.
        link_a = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).first()
        self.assertIsNotNone(link_a)

        # Issue second link B.
        issue_magic_link("supersede@example.com", self.tenant.pk)

        # A must now be superseded.
        link_a.refresh_from_db()
        self.assertIsNotNone(link_a.consumed_at)

        # B must be active.
        link_b = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).first()
        self.assertIsNotNone(link_b)

    def test_consume_superseded_link_fails(self):
        """Consuming a superseded link must raise IdentityError."""
        result_a = issue_magic_link("supersede@example.com", self.tenant.pk)
        issue_magic_link("supersede@example.com", self.tenant.pk)

        link_a = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=False
        ).first()
        self.assertIsNotNone(link_a.consumed_at)

        with self.assertRaises(IdentityError):
            consume_magic_link(result_a.token_raw, self.tenant.pk)

    def test_only_newest_link_can_consume(self):
        """Only the most recently issued link can establish a session."""
        issue_magic_link("supersede@example.com", self.tenant.pk)
        result_b = issue_magic_link("supersede@example.com", self.tenant.pk)

        consumed = consume_magic_link(result_b.token_raw, self.tenant.pk)
        self.assertIsNotNone(consumed)

    def test_replay_newest_link_fails(self):
        """Replaying the newest link after consumption must fail."""
        issue_magic_link("supersede@example.com", self.tenant.pk)
        result_b = issue_magic_link("supersede@example.com", self.tenant.pk)

        consume_magic_link(result_b.token_raw, self.tenant.pk)
        with self.assertRaises(IdentityError):
            consume_magic_link(result_b.token_raw, self.tenant.pk)

    def test_supersession_preserves_tenant_isolation(self):
        """Supersession must only affect the same tenant."""
        other = _make_tenant("super-other")
        Customer.objects.create(tenant=other, email="other@example.com")
        other_identity = CustomerIdentity.objects.create(
            tenant=other, normalized_email="other@example.com"
        )

        # Issue links on primary tenant.
        issue_magic_link("supersede@example.com", self.tenant.pk)
        issue_magic_link("supersede@example.com", self.tenant.pk)

        # Other tenant's link count must be zero.
        self.assertEqual(
            CustomerMagicLink.objects.filter(identity=other_identity).count(), 0
        )

    def test_first_time_guest_supersedion_works(self):
        """First-time guest: identity is created atomically with supersession."""
        # Clear any leftover identity/customer from prior tests.
        CustomerIdentity.objects.filter(
            tenant=self.tenant, normalized_email="guest@example.com"
        ).delete()
        Customer.objects.filter(
            tenant=self.tenant, email__iexact="guest@example.com"
        ).delete()

        # Simulate a guest who already has a Customer record (e.g. from booking hold).
        Customer.objects.create(
            tenant=self.tenant,
            first_name="Guest",
            email="guest@example.com",
        )

        # First issue creates the identity + link.
        result_a = issue_magic_link("guest@example.com", self.tenant.pk)
        self.assertTrue(len(result_a.token_raw) > 0)

        # Second issue (same email, different case) supersedes.
        result_b = issue_magic_link("GUEST@EXAMPLE.COM", self.tenant.pk)
        self.assertTrue(len(result_b.token_raw) > 0)

        links = CustomerMagicLink.objects.filter(
            identity__normalized_email="guest@example.com"
        )
        active = links.filter(consumed_at__isnull=True)
        self.assertEqual(active.count(), 1)

    def test_no_window_multiple_active_links(self):
        """At no point should two links for the same identity be simultaneously active."""
        # Issue multiple links in sequence.
        for _ in range(5):
            issue_magic_link("supersede@example.com", self.tenant.pk)

        links = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        )
        self.assertEqual(links.count(), 1)


# ---------------------------------------------------------------------------
# TASK-CUSTOMER-AUTH-011 — accept_magic_link_request() domain tests
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 1. EXISTING IDENTITY GENERATION
# ---------------------------------------------------------------------------

class ExistingIdentityGenerationTest(TransactionTestCase):
    """Property: generation progresses 0→1→2 on successive accept_magic_link_request() calls."""

    def setUp(self):
        self.tenant = _make_tenant("gen")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="gen@example.com",
            magic_link_request_generation=0,
        )

    def test_first_acceptance_returns_generation_1(self):
        result = accept_magic_link_request(
            email="GEN@EXAMPLE.COM",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result.generation, 1)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 1)

    def test_second_acceptance_returns_generation_2(self):
        # First acceptance
        accept_magic_link_request(
            email="gen@example.com",
            tenant_id=self.tenant.pk,
        )
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 1)

        # Second acceptance
        result = accept_magic_link_request(
            email="gen@example.com",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result.generation, 2)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 2)

    def test_persisted_generation_is_2_after_two_acceptances(self):
        accept_magic_link_request(
            email="gen@example.com",
            tenant_id=self.tenant.pk,
        )
        accept_magic_link_request(
            email="gen@example.com",
            tenant_id=self.tenant.pk,
        )
        persisted = CustomerIdentity.objects.get(pk=self.identity.pk)
        self.assertEqual(persisted.magic_link_request_generation, 2)


# ---------------------------------------------------------------------------
# 2. RETURN METADATA
# ---------------------------------------------------------------------------

class ReturnMetadataTest(TransactionTestCase):
    """Property: result contains exactly tenant_id, identity_id, generation."""

    def setUp(self):
        self.tenant = _make_tenant("meta")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="meta@example.com",
        )

    def test_result_contains_expected_fields(self):
        result = accept_magic_link_request(
            email="META@EXAMPLE.COM",
            tenant_id=self.tenant.pk,
        )
        self.assertIsInstance(result, MagicLinkRequestAccepted)
        self.assertEqual(result.tenant_id, self.tenant.pk)
        self.assertEqual(result.identity_id, self.identity.pk)
        self.assertEqual(result.generation, 1)

    def test_result_does_not_contain_raw_token(self):
        result = accept_magic_link_request(
            email="meta@example.com",
            tenant_id=self.tenant.pk,
        )
        # MagicLinkRequestAccepted has no token_raw or email attributes.
        self.assertFalse(hasattr(result, "token_raw"))
        self.assertFalse(hasattr(result, "email"))
        self.assertFalse(hasattr(result, "deep_link"))

    def test_result_does_not_expose_email_or_deep_link(self):
        result = accept_magic_link_request(
            email="meta@example.com",
            tenant_id=self.tenant.pk,
        )
        field_names = set(result.__dataclass_fields__.keys())
        self.assertNotIn("email", field_names)
        self.assertNotIn("deep_link", field_names)


# ---------------------------------------------------------------------------
# 3. ACTIVE LINK INVALIDATION
# ---------------------------------------------------------------------------

class ActiveLinkInvalidationTest(TransactionTestCase):
    """Property: after accept_magic_link_request(), active links are consumed."""

    def setUp(self):
        self.tenant = _make_tenant("inv")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="inv@example.com",
        )

    def test_active_link_consumed_at_is_set_after_acceptance(self):
        # Create a real active CustomerMagicLink row for the identity.
        raw_token = "active-link-token-xyz"
        link = CustomerMagicLink.objects.create(
            identity=self.identity,
            token_hash=_sha256_hex(raw_token),
            expires_at=timezone.now() + timedelta(hours=1),
            consumed_at=None,
        )
        self.assertIsNone(link.consumed_at)

        # Accept the magic link request.
        result = accept_magic_link_request(
            email="inv@example.com",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result.generation, 1)

        # The active link must now be consumed (without Celery).
        link.refresh_from_db()
        self.assertIsNotNone(link.consumed_at)


# ---------------------------------------------------------------------------
# 4. ALL ACTIVE LINKS INVALIDATED
# ---------------------------------------------------------------------------

class AllActiveLinksInvalidatedTest(TransactionTestCase):
    """Property: all unconsumed CustomerMagicLink rows for the identity are marked consumed."""

    def setUp(self):
        self.tenant = _make_tenant("multi")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="multi@example.com",
        )

    def test_all_active_links_marked_consumed(self):
        # Create multiple active links with different token hashes.
        tokens = []
        for i in range(3):
            raw = f"multi-link-token-{i}"
            tokens.append(raw)
            CustomerMagicLink.objects.create(
                identity=self.identity,
                token_hash=_sha256_hex(raw),
                expires_at=timezone.now() + timedelta(hours=1),
            )

        # Verify they are all active.
        active_count = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).count()
        self.assertEqual(active_count, 3)

        # Accept the magic link request.
        accept_magic_link_request(
            email="multi@example.com",
            tenant_id=self.tenant.pk,
        )

        # All must now be consumed.
        remaining_active = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        ).count()
        self.assertEqual(remaining_active, 0)

        consumed_count = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=False
        ).count()
        self.assertEqual(consumed_count, 3)


# ---------------------------------------------------------------------------
# 5. OLD TOKEN REJECTED AFTER ACCEPTANCE
# ---------------------------------------------------------------------------

class OldTokenRejectedTest(TransactionTestCase):
    """Property: an old magic-link token is rejected after acceptance."""

    def setUp(self):
        self.tenant = _make_tenant("old")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="old@example.com",
        )

    def test_old_token_rejected_after_acceptance(self):
        # Issue a usable magic-link token.
        result = issue_magic_link("OLD@EXAMPLE.COM", self.tenant.pk)
        old_raw_token = result.token_raw

        # Verify the link was issued (active).
        ml = CustomerMagicLink.objects.get(identity=self.identity, consumed_at__isnull=True)
        self.assertIsNotNone(ml)

        # Now accept a magic-link request (which invalidates active links).
        accept_magic_link_request(
            email="old@example.com",
            tenant_id=self.tenant.pk,
        )

        # Refresh the link to confirm it's now consumed.
        ml.refresh_from_db()
        self.assertIsNotNone(ml.consumed_at)

        # Attempt to consume the old token — must fail.
        with self.assertRaises(IdentityError) as ctx:
            consume_magic_link(old_raw_token, self.tenant.pk)
        self.assertEqual(str(ctx.exception), "Invalid or expired verification code.")


# ---------------------------------------------------------------------------
# 6. UNKNOWN EMAIL
# ---------------------------------------------------------------------------

class UnknownEmailTest(TestCase):
    """Property: unknown email returns decoy without creating identity."""

    def setUp(self):
        self.tenant = _make_tenant("unk")

    def test_unknown_email_returns_decoy_generation_zero(self):
        result = accept_magic_link_request(
            email="ghost@unknown-tenant.com",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result.generation, 0)
        self.assertEqual(result.identity_id, 0)
        self.assertEqual(result.tenant_id, 0)

    def test_unknown_email_does_not_create_identity(self):
        initial_count = CustomerIdentity.objects.filter(
            tenant=self.tenant,
            normalized_email="ghost@unknown-tenant.com",
        ).count()
        accept_magic_link_request(
            email="ghost@unknown-tenant.com",
            tenant_id=self.tenant.pk,
        )
        final_count = CustomerIdentity.objects.filter(
            tenant=self.tenant,
            normalized_email="ghost@unknown-tenant.com",
        ).count()
        self.assertEqual(final_count, initial_count)

    def test_unknown_email_does_not_create_magic_link(self):
        before = CustomerMagicLink.objects.count()
        accept_magic_link_request(
            email="ghost2@unknown-tenant.com",
            tenant_id=self.tenant.pk,
        )
        after = CustomerMagicLink.objects.count()
        self.assertEqual(after, before)


# ---------------------------------------------------------------------------
# 7. TENANT ISOLATION
# ---------------------------------------------------------------------------

class TenantIsolationTest(TransactionTestCase):
    """Property: generations progress independently across tenants."""

    def setUp(self):
        self.tenant_a = _make_tenant("iso-a")
        self.tenant_b = _make_tenant("iso-b")
        # Create Customers with the same normalized email in both tenants.
        Customer.objects.create(
            tenant=self.tenant_a,
            email="isolate@example.com",
        )
        Customer.objects.create(
            tenant=self.tenant_b,
            email="isolate@example.com",
        )

    def test_generations_progress_independently(self):
        # Accept on tenant A -> generation 1.
        result_a1 = accept_magic_link_request(
            email="ISOLATE@EXAMPLE.COM",
            tenant_id=self.tenant_a.pk,
        )
        self.assertEqual(result_a1.generation, 1)

        # Accept on tenant B -> generation 1 (independent).
        result_b1 = accept_magic_link_request(
            email="isolate@example.com",
            tenant_id=self.tenant_b.pk,
        )
        self.assertEqual(result_b1.generation, 1)

        # Accept again on tenant A -> generation 2.
        result_a2 = accept_magic_link_request(
            email="isolate@example.com",
            tenant_id=self.tenant_a.pk,
        )
        self.assertEqual(result_a2.generation, 2)

        # Persisted values: A == 2, B == 1.
        identity_a = CustomerIdentity.objects.get(
            tenant=self.tenant_a,
            normalized_email="isolate@example.com",
        )
        identity_b = CustomerIdentity.objects.get(
            tenant=self.tenant_b,
            normalized_email="isolate@example.com",
        )
        self.assertEqual(identity_a.magic_link_request_generation, 2)
        self.assertEqual(identity_b.magic_link_request_generation, 1)

    def test_no_cross_tenant_identity_leakage(self):
        """Accepting on tenant A must not create an identity on tenant B."""
        accept_magic_link_request(
            email="isolated@example.com",
            tenant_id=self.tenant_a.pk,
        )
        b_count = CustomerIdentity.objects.filter(
            tenant=self.tenant_b,
            normalized_email="isolated@example.com",
        ).count()
        self.assertEqual(b_count, 0)


# ---------------------------------------------------------------------------
# R2D2B2 — Generation-aware worker adversarial tests
# ---------------------------------------------------------------------------

"""Adversarial tests for the generation-aware magic-link worker/domain gate.

Covers:
  Test 1: Current-generation issuance succeeds
  Test 2: Stale-generation issuance creates nothing
  Test 3: Stale worker sends no email
  Test 4: Current worker delivers
  Test 5: Intent task resolves its persisted identity and generation
  Test 6: Missing/cross-tenant identity
  Test 7: Core reordering proof (reverse A/B)
  Test 8: Forward execution also safe
"""

# ---------------------------------------------------------------------------
# Helpers (reuse existing _make_tenant / _sha256_hex from module top-level)
# ---------------------------------------------------------------------------

class CurrentGenerationSucceedsTest(TransactionTestCase):
    """Test 1: CURRENT GENERATION SUCCEEDS."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="gen-ok", slug="gen-ok", legal_name="GenOk LLC"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="current@example.com",
            magic_link_request_generation=1,
        )

    def test_current_generation_issues_link(self):
        result = issue_magic_link_for_identity_with_generation(
            identity_id=self.identity.pk,
            tenant_id=self.tenant.pk,
            expected_generation=1,
        )

        # Exactly one CustomerMagicLink created and active.
        links = CustomerMagicLink.objects.filter(identity=self.identity)
        self.assertEqual(links.count(), 1)
        link = links.first()
        self.assertIsNone(link.consumed_at)

        # Generation remains 1 (worker does NOT mutate generation).
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 1)

        # Raw token hashes to persisted token_hash.
        import hashlib
        hashed = hashlib.sha256(result.token_raw.encode("utf-8")).hexdigest()
        self.assertEqual(hashed, link.token_hash)


class StaleGenerationCreatesNothingTest(TransactionTestCase):
    """Test 2: STALE GENERATION CREATES NOTHING."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="gen-stale", slug="gen-stale", legal_name="GenStale LLC"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="stale@example.com",
            magic_link_request_generation=2,
        )

    def test_stale_generation_raises_and_creates_nothing(self):
        with self.assertRaises(IdentityError) as ctx:
            issue_magic_link_for_identity_with_generation(
                identity_id=self.identity.pk,
                tenant_id=self.tenant.pk,
                expected_generation=1,
            )
        self.assertIn("Stale", str(ctx.exception))

        # Zero new CustomerMagicLink rows.
        self.assertEqual(CustomerMagicLink.objects.filter(identity=self.identity).count(), 0)

        # Generation remains 2.
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 2)

    def test_proof_raw_token_not_generated_for_stale_task(self):
        """Spy _generate_token to assert it was NOT called for stale issuance."""
        from apps.customers import identity as identity_mod

        with patch.object(identity_mod, "_generate_token", wraps=identity_mod._generate_token) as mock_gen:
            with self.assertRaises(IdentityError):
                issue_magic_link_for_identity_with_generation(
                    identity_id=self.identity.pk,
                    tenant_id=self.tenant.pk,
                    expected_generation=1,
                )
            # _generate_token must never have been called for a stale task.
            mock_gen.assert_not_called()


class StaleWorkerSendsNoEmailTest(TransactionTestCase):
    """Test 3: STALE WORKER SENDS NO EMAIL."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="worker-stale", slug="worker-stale", legal_name="WorkerStale LLC"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="stalewk@example.com",
            magic_link_request_generation=2,
        )
        self.intent = MagicLinkDeliveryIntent.objects.create(
            identity=self.identity, generation=1
        )

    def test_stale_worker_calls_no_delivery(self):
        from apps.customers.tasks import dispatch_magic_link

        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver:
            dispatch_magic_link(intent_id=self.intent.pk)

            # deliver_magic_link must NOT be called.
            mock_deliver.assert_not_called()

        # No CustomerMagicLink created.
        self.assertEqual(CustomerMagicLink.objects.filter(identity=self.identity).count(), 0)

        # Generation remains 2.
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 2)


class CurrentWorkerDeliversTest(TransactionTestCase):
    """Test 4: CURRENT WORKER DELIVERS."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="worker-ok", slug="worker-ok", legal_name="WorkerOk LLC"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="currentwk@example.com",
            magic_link_request_generation=2,
        )
        self.intent = MagicLinkDeliveryIntent.objects.create(
            identity=self.identity, generation=2
        )

    def test_current_worker_delivers_and_creates_link(self):
        from apps.customers.tasks import dispatch_magic_link

        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver:
            dispatch_magic_link(intent_id=self.intent.pk)

            # Delivery called exactly once.
            self.assertEqual(mock_deliver.call_count, 1)
            call_kwargs = mock_deliver.call_args
            self.assertIn("code", call_kwargs.kwargs)
            delivered_code = call_kwargs.kwargs["code"]

        # One active CustomerMagicLink exists.
        links = CustomerMagicLink.objects.filter(
            identity=self.identity, consumed_at__isnull=True
        )
        self.assertEqual(links.count(), 1)
        link = links.first()

        # Generation remains 2.
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 2)

        # Delivered code hashes to persisted token_hash.
        import hashlib
        hashed = hashlib.sha256(delivered_code.encode("utf-8")).hexdigest()
        self.assertEqual(hashed, link.token_hash)


class IntentTaskContractTest(TransactionTestCase):
    """Test 5: dispatch resolves identity and generation from the intent."""

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="legacy", slug="legacy", legal_name="Legacy LLC"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="legacy@example.com",
            magic_link_request_generation=1,
        )
        self.intent = MagicLinkDeliveryIntent.objects.create(
            identity=self.identity, generation=1
        )

    def test_intent_id_dispatch_creates_link(self):
        from apps.customers.tasks import dispatch_magic_link

        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver:
            dispatch_magic_link(intent_id=self.intent.pk)

            mock_deliver.assert_called_once()

        self.assertEqual(CustomerMagicLink.objects.filter(identity=self.identity).count(), 1)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 1)


class MissingIntentTest(TransactionTestCase):
    """Test 6: MISSING DELIVERY INTENT."""

    def setUp(self):
        self.tenant_a = Tenant.objects.create(
            name="a", slug="mct-a", legal_name="MCT A LLC"
        )
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant_a,
            normalized_email="cross@example.com",
            magic_link_request_generation=1,
        )
        self.intent = MagicLinkDeliveryIntent.objects.create(
            identity=self.identity, generation=1
        )

    def test_intent_resolves_identity_without_tenant_argument(self):
        """The persisted intent supplies the identity and generation."""
        from apps.customers.tasks import dispatch_magic_link
        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver:
            dispatch_magic_link(intent_id=self.intent.pk)
            mock_deliver.assert_called_once()

        persisted_intent = MagicLinkDeliveryIntent.objects.get(pk=self.intent.pk)
        self.assertEqual(persisted_intent.identity_id, self.identity.pk)
        self.assertEqual(persisted_intent.generation, 1)
        self.assertEqual(CustomerMagicLink.objects.filter(identity=self.identity).count(), 1)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.magic_link_request_generation, 1)

    def test_nonexistent_intent(self):
        """A nonexistent intent id returns silently."""
        from apps.customers.tasks import dispatch_magic_link
        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver:
            dispatch_magic_link(intent_id=99999999)
            mock_deliver.assert_not_called()

        self.assertEqual(CustomerMagicLink.objects.filter(identity=self.identity).count(), 0)


class ReverseOrderReorderingProofTest(TransactionTestCase):
    """Test 7: CORE REORDERING PROOF — reverse A/B execution.

    Accept A -> gen 1, accept B -> gen 2.
    Execute worker B (gen=2) FIRST, then worker A (gen=1) SECOND.
    """

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="reorder", slug="reorder", legal_name="Reorder LLC"
        )
        Customer.objects.create(tenant=self.tenant, email="reorder@example.com")

    def test_reverse_order_b_first_a_second(self):
        from apps.customers.tasks import dispatch_magic_link

        # Establish generations via real acceptance.
        result_a = accept_magic_link_request(
            email="REORDER@EXAMPLE.COM",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result_a.generation, 1)

        result_b = accept_magic_link_request(
            email="reorder@example.com",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result_b.generation, 2)

        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email="reorder@example.com"
        )

        # Patch delivery to capture calls without SMTP.
        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver:
            intent_a = MagicLinkDeliveryIntent.objects.get(pk=result_a.intent_id)
            intent_b = MagicLinkDeliveryIntent.objects.get(pk=result_b.intent_id)
            self.assertEqual(intent_a.identity_id, identity.pk)
            self.assertEqual(intent_a.generation, result_a.generation)
            self.assertEqual(intent_b.identity_id, identity.pk)
            self.assertEqual(intent_b.generation, result_b.generation)

            # Execute worker B (gen=2) FIRST — should succeed.
            dispatch_magic_link(intent_id=intent_b.pk)

            # Execute worker A (gen=1) SECOND — should be stale.
            dispatch_magic_link(intent_id=intent_a.pk)

        # Exactly one delivery call (from gen=2 worker).
        self.assertEqual(mock_deliver.call_count, 1)

        # Generation remains 2.
        identity.refresh_from_db()
        self.assertEqual(identity.magic_link_request_generation, 2)

        # Exactly ONE active CustomerMagicLink exists.
        active_links = CustomerMagicLink.objects.filter(
            identity=identity, consumed_at__isnull=True
        )
        self.assertEqual(active_links.count(), 1)

        # Capture the token delivered by gen-2 worker.
        delivered_code = mock_deliver.call_args.kwargs["code"]
        import hashlib
        delivered_hash = hashlib.sha256(delivered_code.encode("utf-8")).hexdigest()

        # Proven: SHA256(delivered) == persisted active token_hash.
        self.assertEqual(delivered_hash, active_links.first().token_hash)

        # Stale gen-1 did NOT supersede — same link remains active.
        stale_count = CustomerMagicLink.objects.filter(
            identity=identity, consumed_at__isnull=True
        ).count()
        self.assertEqual(stale_count, 1)


class ForwardOrderSafeTest(TransactionTestCase):
    """Test 8: FORWARD EXECUTION ALSO SAFE.

    Accept A -> gen 1. Execute worker A (gen=1).
    Then accept B -> gen 2 (invalidates A's link).
    Execute worker B (gen=2).
    """

    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="forward", slug="forward", legal_name="Forward LLC"
        )
        Customer.objects.create(tenant=self.tenant, email="forward@example.com")

    def test_forward_order_a_then_b(self):
        from apps.customers.tasks import dispatch_magic_link

        # Accept A -> generation 1.
        result_a = accept_magic_link_request(
            email="FORWARD@EXAMPLE.COM",
            tenant_id=self.tenant.pk,
        )

        identity = CustomerIdentity.objects.get(
            tenant=self.tenant, normalized_email="forward@example.com"
        )

        # Execute worker A (gen=1) — should succeed.
        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver_a:
            intent_a = MagicLinkDeliveryIntent.objects.get(pk=result_a.intent_id)
            self.assertEqual(intent_a.identity_id, identity.pk)
            self.assertEqual(intent_a.generation, result_a.generation)
            dispatch_magic_link(intent_id=intent_a.pk)

        # A link exists (active).
        self.assertEqual(
            CustomerMagicLink.objects.filter(identity=identity, consumed_at__isnull=True).count(),
            1,
        )

        # Verify worker A delivered.
        self.assertEqual(mock_deliver_a.call_count, 1)

        # Accept B -> generation 2 (invalidates A's link).
        result_b = accept_magic_link_request(
            email="forward@example.com",
            tenant_id=self.tenant.pk,
        )
        self.assertEqual(result_b.generation, 2)

        # Execute worker B (gen=2) — should succeed.
        with patch("apps.customers.tasks.deliver_magic_link") as mock_deliver_b:
            intent_b = MagicLinkDeliveryIntent.objects.get(pk=result_b.intent_id)
            self.assertEqual(intent_b.identity_id, identity.pk)
            self.assertEqual(intent_b.generation, result_b.generation)
            dispatch_magic_link(intent_id=intent_b.pk)

        # Generation == 2.
        identity.refresh_from_db()
        self.assertEqual(identity.magic_link_request_generation, 2)

        # A's link is consumed (invalidated by B acceptance).
        a_links = CustomerMagicLink.objects.filter(
            identity=identity, consumed_at__isnull=False
        ).count()
        self.assertGreaterEqual(a_links, 1)

        # Exactly one active link remains (from B).
        active_links = CustomerMagicLink.objects.filter(
            identity=identity, consumed_at__isnull=True
        )
        self.assertEqual(active_links.count(), 1)

        # B's delivered code hashes to the active token_hash.
        delivered_code = mock_deliver_b.call_args.kwargs["code"]
        import hashlib
        b_hash = hashlib.sha256(delivered_code.encode("utf-8")).hexdigest()
        self.assertEqual(b_hash, active_links.first().token_hash)

        # Old A token is no longer usable (consumed_at set).
        consumed_links = CustomerMagicLink.objects.filter(
            identity=identity, consumed_at__isnull=False
        )
        self.assertGreaterEqual(consumed_links.count(), 1)


# ---------------------------------------------------------------------------
# Canonical resolver tests (TASK-021)
# ---------------------------------------------------------------------------

class ResolveCanonicalCustomerTest(TransactionTestCase):
    """Tests for resolve_canonical_customer() domain function."""

    def setUp(self):
        self.tenant = _make_tenant("resolve")
        self.identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="resolve@example.com",
        )

    def test_existing_canonical_customer_is_returned_unchanged(self):
        """Test 1: existing canonical customer is returned unchanged."""
        existing_customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Alice",
            email="alice@example.com",
        )
        self.identity.canonical_customer = existing_customer
        self.identity.save(update_fields=["canonical_customer"])

        result = resolve_canonical_customer(
            identity_id=self.identity.pk,
            tenant_id=self.tenant.pk,
        )

        self.assertEqual(result.pk, existing_customer.pk)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.canonical_customer_id, existing_customer.pk)

    def test_one_same_tenant_link_backfills_canonical_customer(self):
        """Test 2: one same-tenant historical link backfills canonical_customer and returns it."""
        guest_customer = Customer.objects.create(
            tenant=self.tenant,
            first_name="Guest",
            email="guest@example.com",
        )
        CustomerIdentityLink.objects.create(identity=self.identity, customer=guest_customer)

        result = resolve_canonical_customer(
            identity_id=self.identity.pk,
            tenant_id=self.tenant.pk,
        )

        self.assertEqual(result.pk, guest_customer.pk)
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.canonical_customer_id, guest_customer.pk)

    def test_zero_or_multiple_links_raise_unresolved_error_and_leave_null(self):
        """Test 3: unresolved link counts never assign a canonical customer."""
        with self.subTest("zero links"):
            with self.assertRaises(CustomerProfileUnresolvedError):
                resolve_canonical_customer(
                    identity_id=self.identity.pk,
                    tenant_id=self.tenant.pk,
                )
            self.identity.refresh_from_db()
            self.assertIsNone(self.identity.canonical_customer_id)

        multiple_identity = CustomerIdentity.objects.create(
            tenant=self.tenant,
            normalized_email="multiple@example.com",
        )
        customer_a = Customer.objects.create(
            tenant=self.tenant,
            first_name="Alice",
            email="alice2@example.com",
        )
        customer_b = Customer.objects.create(
            tenant=self.tenant,
            first_name="Bob",
            email="bob2@example.com",
        )
        CustomerIdentityLink.objects.create(identity=multiple_identity, customer=customer_a)
        CustomerIdentityLink.objects.create(identity=multiple_identity, customer=customer_b)

        with self.subTest("multiple links"):
            with self.assertRaises(CustomerProfileUnresolvedError):
                resolve_canonical_customer(
                    identity_id=multiple_identity.pk,
                    tenant_id=self.tenant.pk,
                )
            multiple_identity.refresh_from_db()
            self.assertIsNone(multiple_identity.canonical_customer_id)
