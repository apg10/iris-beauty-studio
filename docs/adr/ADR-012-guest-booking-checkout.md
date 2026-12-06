# ADR-012: Anonymous guest booking and Stripe Checkout confirmation

**Status:** Accepted for the customer booking confirmation slice
**Date:** 2026-10-31
**Scope:** Customer booking hold creation, Checkout Sessions, webhook confirmation,
hold status, and the native customer-mobile CTA.

## Decision

Guests may create a booking hold through the public slug-scoped endpoint:

```text
POST /api/customer/shops/{slug}/bookings/hold/
POST /api/customer/shops/{slug}/bookings/hold/{hold_id}/pay/
GET  /api/customer/shops/{slug}/bookings/hold/{hold_id}/status/
```

The established authenticated operator hold endpoint and the admin PaymentIntent
API remain unchanged. The customer API resolves the tenant from the URL slug;
client-supplied tenant IDs, prices, amounts, payment states, and booking states
are ignored.

## Guest ownership and idempotency

The hold request requires an `Idempotency-Key` header (a body value is accepted
for clients that cannot set headers). The key is stored uniquely on
`BookingHold`. A retry with the same key and the same selection/customer payload
returns the original hold. Reuse of the key for a different request returns
`409 Conflict`. The key is durable and is the duplicate-hold boundary.

The response to a newly-created guest hold includes a cryptographically random
capability token exactly once. Only its SHA-256 hash is stored in
`BookingHold.guest_token_hash`. The raw token is not logged, placed in a URL,
persisted, or sent to analytics. A same-key replay does not mint or reveal a
second raw token; clients that lose the original response must use a new key,
which creates a new hold after availability is revalidated.

Guest customers are tenant-owned `Customer` rows. A guest may not recover a
hold by email or phone; every read/pay/status operation requires the capability
token or an authenticated Customer Bearer session owning the Customer row.

## Hold and quote contract

The server validates service, location, staff assignment, service eligibility,
timezone-aware slot, and current availability inside the hold transaction. The
hold stores the complete server-owned quote and policy snapshot. Hold expiry is
at least 30 minutes (and is bounded to Stripe's Checkout Session lifetime when
creating the session). `ACTIVE` holds block availability; expired/released holds
cannot be paid or confirmed.

## Payment transport

Customer checkout uses Stripe Checkout Sessions in test mode only. The backend
creates a local `Payment` from the frozen hold quote, then creates a Checkout
Session with server-owned line-item amount/currency and metadata. The session ID
is stored in nullable unique `Payment.provider_checkout_session_id`. Existing
PaymentIntent provider and admin APIs remain supported and are not replaced.

The pay operation is idempotent for an existing pending/processing Checkout
Session on the hold. Stripe secrets remain backend-only; no card data is stored.

## Webhook and confirmation

`checkout.session.completed` is accepted only when its session ID resolves to a
Stripe Payment for the same booking hold. The handler locks the Payment and
hold, marks the Payment succeeded, and invokes the existing transactional
`confirm_paid_booking_hold` service. That service rechecks Payment context,
hold linkage, expiry, availability, and tenant ownership before creating one
confirmed Booking, service snapshot, and status-history row. Duplicate provider
events are no-ops through `WebhookEvent.provider_event_id`.

Webhook processing never consumes, rotates, or reveals a guest capability token.
Unknown sessions, mismatched Payment→Hold links, failed payments, and expired or
conflicting holds create explicit failed webhook evidence without creating a
booking.

## Status and authorization

The status endpoint is deliberately minimal: hold status, expiry, payment state,
booking ID, and server-owned quote amounts. Authenticated Customer Bearer
requests must own the hold's Customer in the slug tenant. Guest requests must
present the capability token in `X-Booking-Capability`. Guest capability tokens
are never accepted as Customer Bearer sessions. Hold IDs alone are never
authorization.

## Mobile flow

`BookingStepReview` exposes a `Book Now` CTA. The client sends the selected
service/location/staff/slot and a generated idempotency key, retains the returned
capability token in memory, opens the returned Checkout URL, and polls status.
It renders processing, confirmed, cancelled, and expired outcomes. It never
calculates or decides payment/booking state and never puts the capability token
in a URL or analytics event.

## Non-goals and risks

This ADR does not add real-mode charges, deployment changes, customer email
recovery, refunds, or a new authentication strategy. Stripe test credentials
must be configured for an actual checkout; unit tests mock the provider. A
future durable reconciliation job may recover provider/database failures, but
webhook idempotency and the Payment→Hold linkage are mandatory for this slice.
