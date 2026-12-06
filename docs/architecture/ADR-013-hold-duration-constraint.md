# ADR-013: Hold Duration Constraint for Stripe Checkout Sessions

- **Status:** PROPOSED
- **Date:** 2026-10-31

## Context

Stripe Checkout sessions have a minimum expiry of 30 minutes. BarberOS allows the
approved booking policy to configure `payment_timeout_minutes` per tenant. The
default is 1440 minutes (24 hours), but a tenant may configure a lower value.

Guest checkout creates a booking hold before creating the Stripe Checkout
session. If the hold expires before the checkout session, the hold is lost before
the customer can complete payment. The hold must therefore remain valid for at
least the provider's checkout lifetime, including the time needed to create the
provider session.

## Decision

Guest checkout holds use the following expiry margin:

```python
max(31, policy.payment_timeout_minutes)
```

The 31-minute floor accounts for Stripe's 30-minute minimum and adds a one-minute
buffer. The buffer prevents a race condition between creating the hold and
calling the payment provider.

Admin/internal booking holds use
`policy.payment_timeout_minutes` directly. These flows do not involve Stripe
Checkout, so the provider-specific safety floor is not applicable.

## Consequences

### Positive

- Prevents a race condition where a hold expires during checkout session
  creation or before the customer can complete the checkout session.
- Keeps the Stripe-specific constraint localized to the guest checkout flow.
- Preserves the configured policy timeout for admin/internal booking flows that
  do not use Stripe Checkout.

### Negative

If a tenant sets `payment_timeout_minutes` below 31, the effective guest hold
duration is longer than configured. This is acceptable because:

1. The default is 1440 minutes (24 hours), which is far above 31 minutes.
2. A hold duration below 31 minutes is impractical for a real booking scenario.
3. The constraint is a safety floor, not a policy override.

## Alternatives Considered

1. **Use `policy.payment_timeout_minutes` directly for guest checkout.** This
   accepts the race-condition risk that the hold may expire before or during
   Stripe Checkout session creation.
2. **Use a fixed 30-minute minimum with no buffer.** This is too tight because
   hold creation and the provider call can consume part of that interval.
3. **Document the constraint only in the booking policy model.** This is
   insufficient without enforcement at the guest checkout hold creation point.

## References

- `backend/apps/bookings/customer_views.py:333` — guest checkout hold expiry
  uses `max(31, policy.payment_timeout_minutes)`.
- `backend/apps/bookings/models.py:84` — `payment_timeout_minutes` default is
  1440 minutes.
- `backend/apps/bookings/views.py:151,411` — admin hold creation uses
  `policy.payment_timeout_minutes` directly, without the Stripe constraint.
