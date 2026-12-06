# Payments Domain

## Current Scope

`TASK-020A` adds the schema foundation for the shared BarberOS Payment Layer.

Implemented models:

- `Payment` - tenant-scoped payment record for booking and order contexts.
- `Refund` - tenant-scoped refund record linked to a payment.
- `WebhookEvent` - provider webhook idempotency/audit record.

## Payment

Payment belongs to one tenant and may optionally reference a tenant-owned customer.
It uses `context_type` plus `context_id` so the same table can support Booking and
Order payment flows without coupling this schema slice to either API.

Supported providers:

- `STRIPE`
- `MANUAL`
- `CASH`
- `CARD_IN_PERSON`

Supported statuses:

- `PENDING`
- `PROCESSING`
- `SUCCEEDED`
- `FAILED`
- `CANCELLED`
- `REFUNDED`
- `PARTIALLY_REFUNDED`

Invariants:

- Amount is non-negative.
- Currency is normalized to uppercase and must be a three-letter code.
- Customer, when present, must belong to the same tenant.
- `provider_payment_id` is unique per provider when present.
- `context_id` must be positive.

## Refund

Refund belongs to one tenant and one payment.

Invariants:

- Refund payment must belong to the same tenant.
- Refund currency must match the payment currency.
- Amount is non-negative.
- Total active refunds cannot exceed the original payment amount.
- `provider_refund_id` is unique when present.

`FAILED` and `CANCELLED` refunds do not count against the active refund total.

## WebhookEvent

WebhookEvent stores provider webhook events for idempotent future processing.

Invariants:

- `provider_event_id` is globally unique.
- Default status is `RECEIVED`.

## Deferred

The initial schema slice intentionally did not implement:

- Additional payment APIs beyond the implemented payment intent, admin read, and
  manual booking payment recording endpoints.
- Stripe adapter or PaymentIntent creation.
- Webhook signature validation or side effects.
- Booking confirmation from payment success.
- Refund APIs or automated refund policy execution.

## TASK-020B1: Payment Intent Domain + API ✅ COMPLETE

Implemented in this task:

- `backend/apps/payments/domain.py` — provider abstraction and
  `create_booking_hold_payment_intent()` domain service.
- `backend/apps/payments/serializers.py` — read-only payment intent result serializer.
- `backend/apps/payments/views.py` — `POST /api/admin/payments/booking-holds/{hold_id}/intent/`
  endpoint requiring OWNER/MANAGER role.
- `backend/apps/payments/urls.py` — router mounting the intent endpoint.

Domain rules:

- Only ACTIVE, non-expired holds can create payment intents.
- Idempotent: returns existing PENDING/PROCESSING payment when one exists on the hold.
- Computes deposit amount from effective booking policy (service-level or tenant default).
- NONE → 400, FULL → full price with `FULL_PAYMENT` purpose,
  FIXED/PERCENTAGE → deposit with `DEPOSIT` purpose.
- Creates a local PENDING Payment linked to `BookingHold.payment` before invoking the provider, then stores provider identifiers and moves the Payment to PROCESSING.
- If Stripe is not configured, the endpoint returns 503 before creating a local Payment.
- Does not confirm bookings or mark payments SUCCEEDED.
- Existing PENDING/PROCESSING linked payments are returned idempotently without duplicate provider calls.

Not yet wired: payment-backed booking confirmation, refund execution, customer
public auth, frontend booking portal integration, or live Stripe secrets.

## TASK-020C: Stripe Webhook Processing ✅ COMPLETE

Implemented in this task:

- `POST /api/webhook/stripe/` for Stripe-style provider webhooks.
- `backend/apps/payments/webhook.py` domain processing for signature validation,
  event parsing, `WebhookEvent` idempotency, and `Payment` status transitions.
- Focused HTTP/domain tests in `backend/tests/test_payment_webhook.py`.

Webhook rules:

- `STRIPE_WEBHOOK_SECRET` is backend-only and read from environment-backed settings.
- Invalid signatures return 400 and do not create `WebhookEvent` rows.
- Malformed JSON and missing provider event IDs return 400 before persistence.
- Valid webhook events persist one `WebhookEvent` per unique `provider_event_id`.
- Duplicate `provider_event_id` deliveries return 200 without repeating side effects.
- Supported Stripe event types transition matching `Payment` rows found by
  `provider=STRIPE` and `provider_payment_id`:
  - `payment_intent.processing` → `PROCESSING`
  - `payment_intent.succeeded` → `SUCCEEDED`
  - `payment_intent.payment_failed` → `FAILED`
  - `payment_intent.canceled` → `CANCELLED`
- Missing payments, unsupported event types, missing PaymentIntent IDs, and invalid
  state transitions create `WebhookEvent.FAILED` records without booking side effects.
- Processing does not create `Booking`, does not create `BookingService`, does not
  create `BookingStatusHistory`, and does not mark `BookingHold.CONFIRMED`.

Still deferred: refund execution, customer public auth, frontend booking portal
integration, and live Stripe API calls.

## Customer PaymentIntent FAILED replacement

For a customer-owned ACTIVE, unexpired hold, a `FAILED` Payment is terminal and
remains as provider/audit evidence. Repeating its original local idempotency key
raises a deterministic state error; it creates no new local Payment and makes no
provider call. A fresh local idempotency key may create one replacement Payment
from the hold's complete frozen quote, atomically repoint `BookingHold.payment`,
and use the replacement's own stable provider key. `PENDING` retry behavior is
unchanged: it retries the existing local Payment rather than creating a
replacement. A late `succeeded` webhook for the old `FAILED` Payment is an
invalid terminal transition and cannot confirm or relink the hold.

## Verified webhook metadata fallback

When a verified Stripe event arrives before its locally created PaymentIntent ID
was persisted, the webhook may use Stripe metadata only to locate a local
candidate. It accepts strictly decimal payment, tenant, hold, and customer IDs
only when they exactly match a current unbound `PENDING` or `PROCESSING` Stripe
booking Payment and its tenant-scoped `BookingHold.payment` link. It binds that
event's PaymentIntent ID atomically before applying the normal transition.
Missing, malformed, stale, replaced, terminal, or mismatched metadata creates a
failed webhook event with no Payment, hold, or booking side effect.

## TASK-020D1: Paid Booking Confirmation Domain ✅ COMPLETE

Implemented in this task:

- `confirm_paid_booking_hold()` in `backend/apps/bookings/domain.py`.
- Focused domain tests in `backend/tests/test_paid_booking_confirmation.py`.

Domain rules:

- Only ACTIVE, non-expired holds can be confirmed.
- The hold must have a same-tenant linked `Payment` with `context_type=BOOKING`,
  `context_id=hold.id`, and `status=SUCCEEDED`.
- The paid amount must not exceed the booking subtotal.
- Final conflict validation runs transactionally before creating booking records.
- The Booking stores the visible service interval; the hold remains the occupied
  interval including service buffers.
- Duplicate calls for an already-confirmed hold return the existing booking and
  do not duplicate Booking, BookingService, or BookingStatusHistory records.
- Stripe webhook wiring is implemented in TASK-020D2.

## TASK-020D2: Webhook Paid Booking Confirmation ✅ COMPLETE

Implemented in this task:

- `payment_intent.succeeded` webhook processing calls `confirm_paid_booking_hold()`
  for matching `Payment.ContextType.BOOKING` payments.
- Duplicate provider event delivery remains idempotent through `WebhookEvent`.
- `ORDER` payments can move to `SUCCEEDED` without booking side effects.
- Non-succeeded PaymentIntent events update payment status without booking side effects.
- If payment succeeds but booking confirmation fails, `WebhookEvent` is marked
  `FAILED` with explicit error details while preserving the backend-owned payment
  transition.

## TASK-020E1: Confirmation Failure Audit ✅ COMPLETE

Implemented in this task:

- Booking-confirmation failures after `Payment.SUCCEEDED` now include structured
  audit details in `WebhookEvent.error_message`:
  - stable failure text
  - `payment_id=<id>`
  - `context_type=<context_type>`
  - `context_id=<context_id>`
  - exception class name and message
- Released, expired, and conflict failure paths are covered by focused webhook
  tests.
- ORDER payment success remains `WebhookEvent.PROCESSED` with no booking side effects
  and no error message.

## TASK-020F1: Admin Payment Read API ✅ COMPLETE

Implemented in this task:

- `GET /api/admin/payments/` lists payments for the authenticated tenant.
- `GET /api/admin/payments/{id}/` retrieves a tenant-owned payment detail.
- OWNER and MANAGER tenant members may read payment records; BARBER members are
  explicitly forbidden for now.
- List/detail responses expose payment metadata needed for admin visibility while
  excluding `provider_client_secret`.
- Optional list filters are supported for `status`, `context_type`, and `provider`;
  invalid filter values return 400.
- Cross-tenant payments are excluded from lists and return 404 on detail lookup.
- The endpoint remains read-only: no create, update, delete, refund execution,
  manual payment mutation, or Stripe/webhook side effects were added.

## TASK-020G1: Admin Manual Booking Payment API ✅ COMPLETE

Implemented in this task:

- `POST /api/admin/payments/manual/` records a backend-owned manual/in-person
  payment against an existing tenant-owned booking.
- OWNER and MANAGER tenant members may record payments; BARBER members are
  forbidden.
- Supported providers are `CASH`, `CARD_IN_PERSON`, and `MANUAL` only.
- The endpoint creates a `Payment` with `context_type=BOOKING`,
  `payment_purpose=REMAINING_BALANCE`, `status=SUCCEEDED`, and the booking's
  currency/customer.
- The request tenant scopes the booking lookup; cross-tenant bookings return 404.
- The payment amount must be positive and cannot exceed `Booking.remaining_amount`.
- Recording a manual booking payment decrements `Booking.remaining_amount`
  transactionally, but does not change booking lifecycle status.
- Response serialization reuses the admin-safe payment serializer and excludes
  `provider_client_secret`.

Still deferred: refunds, order payments, payment settings, Stripe/manual provider
reconciliation, customer payment APIs, and automatic lifecycle/status changes from
manual payments.

## TASK-020G2: Admin Booking Payment Summary ✅ COMPLETE

Implemented in this task:

- `backend/apps/bookings/views.py` — added `payment_summary` read-only field to
  `BookingReadSerializer`.
- `backend/tests/test_booking_api.py` — seven focused tests covering unpaid,
  partially paid, fully paid, deposit snapshots, non-succeeded payment exclusion,
  cross-tenant payment exclusion, and secret non-exposure.
- No migrations or schema changes. Pure serializer logic.

The `payment_summary` object contains:

```json
{
  "paid_amount": Decimal string of booking deposit_paid_amount plus SUCCEEDED booking payments for this booking,
  "remaining_amount": Decimal string of current booking.remaining_amount,
  "currency": "ISO 4217 code",
  "payment_status_summary": "UNPAID | PARTIALLY_PAID | PAID"
}
```

The serializer uses `context_type=BOOKING`, `context_id=booking.id`, and `status=SUCCEEDED`
to scope same-tenant manual/in-person booking payments. Deposit payments confirmed from holds
are represented by the booking's `deposit_paid_amount` snapshot. It does not expose
`provider_client_secret`. The list endpoint inherits the field automatically via the existing
`BookingReadSerializer`.
