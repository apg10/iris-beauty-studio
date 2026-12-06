# ADR-011: Customer booking and payment contract

**Status:** Accepted — 2026-09-22
**Scope:** Customer booking holds, customer payments, payment confirmation, and
hold expiry. This ADR defines contracts only; it implements no endpoint,
provider, schema change, or mobile checkout UI.

## Context

The frozen BarberOS architecture assigns availability, booking state, payment
state, pricing, permissions, and tenancy to the backend. A booking hold blocks a
slot during payment, and a verified, idempotent webhook is authoritative for
payment success and booking confirmation.

The current backend has operator-only hold and PaymentIntent endpoints, an
unimplemented Stripe provider, webhook confirmation, and lazy hold expiry. The
Customer Mobile app can select a slot and show a review, but must not initiate
payment yet.

This ADR resolves the customer-facing trust boundaries required before checkout
work begins. The Expo customer-client exception does not alter these backend
contracts.

## Decisions

### 1. Customer identity and ownership

- Catalog, locations, staff, and availability remain public reads.
- Every customer operation that creates or reads a hold, payment, booking, or
  booking status requires a valid tenant-scoped Customer Bearer opaque token.
- The token is issued only after magic-link verification. Email, telephone,
  UUIDs, hold IDs, payment IDs, or booking IDs are never authorization.
- Customer checkout is not anonymous in this version. A request must resolve
  tenant plus the authenticated customer's `canonical_customer`; requests
  without resolved customer ownership fail.
- Every customer resource lookup scopes by tenant and authenticated customer.
  An identifier is a locator only, never a credential.
- `CustomerIdentityLink` remains a many-row historical association. It must not
  become unique by identity and must never be resolved using `first()`, newest,
  oldest, email, or telephone.
- `CustomerIdentity.canonical_customer` is the sole authoritative mapping for
  new customer-owned holds, payments, and bookings. It must belong to the same
  tenant as the identity.
- Backfill/resolution rules are deterministic: an existing canonical customer
  is used; a null canonical with exactly one valid same-tenant historical link
  is a safe backfill candidate; zero links require explicit profile/identity
  creation; multiple links remain unresolved pending explicit reconciliation.
- Authenticated customer endpoints return `409 CUSTOMER_PROFILE_UNRESOLVED`
  when canonical ownership is unresolved. They do not return 401 and do not
  choose a historical customer arbitrarily.
- Future historical reads may aggregate canonical and historical linked
  customers. New writes always use `canonical_customer` only.

### 2. Customer BookingHold contract

The customer hold endpoint is customer-owned and server-owned.

- The client may submit only `service_id`, `location_id`, `staff_member_id`, and
  `start_at`, plus explicitly approved non-financial request metadata when a
  later contract adds it.
- The backend derives and validates customer, tenant, service duration,
  buffered `end_at`, availability, pricing, currency, effective booking policy,
  `due_now`, remaining balance, and `expires_at`.
- The hold response may expose a hold identifier for subsequent routing. It
  does not grant access and every later read/write checks customer ownership.
- The hold must be created transactionally after final availability validation.
  Client price, currency, policy, payment status, end time, and expiry values
  are not accepted.
- No `BookingQuote` aggregate is introduced for the current single-service
  model. The frozen financial quote belongs directly to `BookingHold`.
- A hold quote snapshots `service_name_snapshot`, `service_price_snapshot`,
  `duration_minutes_snapshot`, `currency`, `subtotal_amount`,
  `due_now_amount`, `remaining_amount`, and `booking_policy_snapshot`.
  Existing `expires_at` remains authoritative.
- Quote invariants are server-enforced: subtotal, due-now, and remaining are
  non-negative; due-now is no greater than subtotal; and due-now plus remaining
  equals subtotal.
- PaymentIntent creation consumes this frozen hold quote only. It must not
  recalculate money from mutable `Service` or `BookingPolicy` rows.

### 3. Customer PaymentIntent contract

- A customer can create an intent only for their own ACTIVE, unexpired hold.
- The request contains a hold identifier and a stable idempotency key. It does
  not accept amount, currency, payment purpose, customer, tenant, or provider
  state from the mobile client.
- The backend uses the hold's server-owned financial quote/policy to determine
  `subtotal`, `total`, `due_now`, `remaining_balance`, currency, and purpose.
- A response may return the client secret, a public/local payment identifier,
  status, the backend-owned monetary summary, the policy summary, and expiry.
  It never returns provider secrets.
- Repeating the same idempotency key returns the same logical local intent and
  must not create another Stripe PaymentIntent.

### 4. Stripe provider and idempotency

- Stripe runs exclusively in the backend provider adapter. `STRIPE_SECRET_KEY`
  and `STRIPE_WEBHOOK_SECRET` never reach the mobile client or application logs.
- Intent creation has two idempotency layers: a local Payment/hold record and a
  stable idempotency key forwarded to Stripe.
- Stripe metadata may contain correlation values such as tenant, local payment
  ID, hold ID, and customer ID. The webhook resolves and authorizes against
  local records; it never treats returned provider metadata as authority.
- The backend alone converts the canonical monetary representation to Stripe
  minor units. The mobile API receives the project-standard money format and
  does no deposit, balance, or minor-unit calculation.

### 5. Confirmation and customer status

- A PaymentSheet/device result is provisional UI feedback only. It can show
  `Processing payment…`; it never confirms a booking.
- Only a verified Stripe webhook may transition payment state and call the
  idempotent paid-booking confirmation transaction.
- The customer subsequently reads only their own payment/booking status using
  Customer Bearer authentication. A customer endpoint may report status but
  cannot mark a payment as succeeded or confirm a booking.

### 6. Expiry and late-payment reconciliation

- Celery Beat is mandatory Booking Core infrastructure. It runs hold expiry
  every one minute; lazy expiry checks remain a defensive second layer.
- Expiry processing is batched, idempotent, and safe under concurrent workers.
  Every ACTIVE hold with `expires_at <= now()` becomes EXPIRED exactly once.
- PaymentIntent creation may atomically set an explicit, policy-configured
  payment deadline for its ACTIVE hold. The client cannot extend that deadline.
- If a verified payment succeeds after the hold expired and capacity was
  released, no booking is created. The payment remains auditable, the failed
  confirmation/reconciliation path is recorded, and a provider-backed refund or
  reconciliation workflow is required. No code may fabricate a reservation to
  match a late payment.
- This late-success path is a mandatory provider/webhook test case before live
  payment activation.

### 7. Checkout UI data authority

- Catalog price is selection-only. It stops being financial authority when the
  customer creates a hold.
- Checkout renders the backend response exactly: at minimum currency, subtotal
  or total, `due_now`, `remaining_balance`, effective policy, and expiry.
- The mobile client does not compute deposits, balance, price, or currency.

## Required implementation sequence

Each item below is a separate reviewed microtask and commit. This list is an
execution order, not authorization to batch or skip a cloud review gate.

1. **Canonical customer schema:** add the same-tenant
   `CustomerIdentity.canonical_customer` mapping and migration only.
2. **Canonical ownership resolver:** add deterministic resolution/backfill
   behavior plus unresolved-profile tests; do not create a customer hold yet.
3. **BookingHold quote schema:** add frozen quote snapshot fields and database
   invariants/migration only.
4. **Quote computation:** create the server-owned hold quote from service and
   policy once, with focused financial invariant tests.
5. **Customer hold contract:** add the Customer Bearer-protected hold endpoint,
   canonical ownership checks, server-owned derivation, and tenant/customer
   tests.
6. **Customer PaymentIntent contract:** add owned ACTIVE-hold intent creation,
   request idempotency, server-owned quote response, and tests.
7. **Stripe adapter:** implement the backend-only provider adapter and Stripe
   idempotency forwarding; add provider-contract tests.
8. **Webhook reconciliation:** cover payment success after expired/released
   hold, preserve no-booking behavior, and define/refine refund reconciliation.
9. **Customer status endpoint:** expose tenant/customer-owned payment and
   booking status without provider secrets or customer-driven transitions.
10. **Expo auth integration:** add magic-link token persistence and authenticated
   customer API transport in the native client.
11. **Checkout UI:** integrate the server-owned quote, PaymentSheet, processing,
   status polling, and confirmation UI only after the preceding contracts pass.

The bounded one-minute periodic hold-expiry prerequisite is complete in commits
`f57f618`, `0aa0774`, and `d9562e4`.

## Consequences

- The current Customer Mobile `Continue to checkout` placeholder remains
  non-financial until these backend contracts exist.
- No customer checkout, customer hold, or customer payment endpoint is implied
  by this ADR; implementation requires a separately authorized microtask.
- The existing lazy-expiry-only implementation does not satisfy this ADR or the
  master architecture by itself.
- Backend/worker/deployment changes, payments, customer authorization, schema
  changes, and provider integration require a fresh scoped cloud review before
  editing.

## Sources

- `BarberOS_OpenCode_Project_Context_Master.pdf`, sections 7–10 and 16.
- `docs/domain/payments.md`.
- `docs/api/customer-magic-link-auth.md`.
- Cloud payment-contract review, 2026-09-22.
