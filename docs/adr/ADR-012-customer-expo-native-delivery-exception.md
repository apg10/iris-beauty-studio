# ADR-012: Customer Expo native delivery exception

**Status:** Accepted — explicitly approved by the operator on 2026-10-03.
**Scope:** Customer frontend delivery platform only.

## Context

The master PDF defines a Customer PWA in section 2 (page 2), freezes React/Vite
and independent Customer/Admin PWAs in section 3 (page 3), and defers native
apps in section 14 (page 12). The existing Customer Mobile implementation uses
React Native and Expo. This conflict was reported during
`CUSTOMER-UI-DESIGN-TOKENS-001C`; the operator explicitly resolved it rather than
silently treating the native implementation as compliant with those clauses.

## Decision

Expo Customer Mobile is an explicitly approved exception to the PDF's
native-app deferral:

- Customer experience: native mobile application using React Native + Expo.
- Delivery priority: Android-first.
- Canonical Customer implementation: `frontend/customer-mobile`.
- Admin experience, including Barber Workspace: remains React/Vite web/PWA
  unless separately approved later.
- Do not revert the approved Expo work to a Customer PWA.

This decision supersedes only the Customer PWA platform designation in PDF
section 2, the Customer application of the React/Vite and independent-PWA
requirements in section 3, and the native-app deferral in section 14 for
Customer Mobile. All other PDF constraints and product responsibilities remain
applicable unless explicitly overridden later.

## Unchanged boundaries

This exception does not change:

- Modular Django/DRF backend architecture or API contracts.
- PostgreSQL shared-schema tenancy model or tenant isolation rules.
- Customer identity/auth model, opaque Customer Bearer sessions, or magic-link
  semantics; it introduces no JWT or new authentication authority.
- Canonical-customer ownership or BookingHold ownership and server-owned quotes.
- Booking/domain contracts or backend availability/state authority.
- Shared payment architecture, backend Stripe-provider responsibility, or
  verified, idempotent webhook authority.

[ADR-011](ADR-011-customer-booking-payment-contract.md) remains unchanged.

## Consequences and execution limits

- Agents should read this explicit exception alongside the PDF and must not
  repeatedly block Customer Mobile UI tasks solely on the resolved platform
  conflict.
- This ADR does not authorize auth implementation, token persistence, holds,
  PaymentIntent, Stripe, payment polling, checkout, confirmation, or new
  business flows. Each still requires its own approved task and review gates.
- No backend, schema, Docker, deployment, or networking change is authorized.
  The PDF's web-delivery diagrams are not native packaging instructions.
- `frontend/customer` is not the canonical Customer delivery target. This
  decision does not delete or migrate that existing scaffold.
- The current implementation continues on `main`; no alternate branch, clone,
  or worktree is introduced by this decision.

## Review

Local OpenCode cloud review approved this documentation scope before editing.
No `CLOUD_CONTEXT_MISMATCH` occurred. The review was bound to `main` at
`b9de4345f39b20bcc37d3cdd293592d7a39b85b3`.
