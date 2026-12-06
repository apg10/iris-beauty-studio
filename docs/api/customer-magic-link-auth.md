# Customer Magic-Link Auth API

## Overview

Public, tenant-scoped magic-link authentication for native Customer clients. Uses opaque one-time codes and rotated opaque session tokens — **no JWT**.

## API Routes

### POST `/api/customer/shops/{tenant_slug}/auth/magic-link/`

Issue a one-time verification code to the given email address.

- **Public**: No authentication required.
- **Tenant-scoped**: `tenant_slug` from URL path.
- **Throttled**: 5/hour per tenant+IP, 3/hour per tenant+SHA-256(normalized email).

**Request:**

```json
{
  "email": "customer@example.com"
}
```

**Response (202 Accepted):**

Always returns the same response for known and unknown emails:

```json
{
  "status": "accepted"
}
```

**Behavior:**

1. Resolves tenant by `tenant_slug` (must be active).
2. Normalizes email (casefold + strip).
3. Looks up `CustomerIdentity` within the tenant.
4. If no identity and no matching `Customer`, returns 202 without creating
   delivery work.
5. If identity exists (or is created for first-time guests), creates one
   durable `MagicLinkDeliveryIntent` for the accepted generation and publishes
   its `intent_id` after commit.
6. The Celery worker claims the intent with a 30-second lease, generates the
   one-time code, and sends the deep-link email via centralized delivery. SMTP
   is never performed while a database lock is held; retry and lease recovery
   are durable. Task arguments contain only the intent ID, never an email or
   raw code.
7. **Never** reveals whether the email corresponds to an existing account.

The commit is the acceptance boundary: publication is registered with
`transaction.on_commit`, so the broker is never called before the identity,
generation, superseded intents, and new `PENDING` intent commit together. If
publication fails after commit, the callback swallows the broker exception
without logging provider details or PII; the `PENDING` intent remains durable
and is eligible for recovery by the delivery sweep. Unknown emails create no
identity, intent, or Celery task while retaining the same `202` response.

---

### POST `/api/customer/shops/{tenant_slug}/auth/magic-link/consume/`

Exchange a magic-link code for an opaque session token.

- **Public**: No authentication required.
- **Tenant-scoped**: `tenant_slug` from URL path.
- **Throttled**: 10/hour per tenant+IP and 60/hour tenant-wide. The tenant-wide
  guard prevents distributed unique-code abuse; it never keys by raw code.

**Request:**

```json
{
  "code": "opaque-magic-code-string"
}
```

**Response (200 OK):**

```json
{
  "session_token": "opaque-session-token",
  "expires_at": "2026-09-17T14:30:00Z",
  "authenticated": true
}
```

**Response (400 Bad Request) — uniform for all error cases:**

```json
{
  "detail": "Invalid or expired verification code."
}
```

**Behavior:**

1. Resolves tenant by `tenant_slug`.
2. Validates opaque `code` parameter.
3. Reuses `consume_magic_link()` domain logic (unchanged).
4. Returns opaque `session_token`, session expiry, and authenticated status.
5. **Never** exposes token hashes, identity IDs, Customer IDs, Booking IDs, or PII.

**Error cases (all return 400):**

- Invalid code
- Expired code
- Replayed/consumed code
- Cross-tenant code

---

### GET `/api/customer/shops/{tenant_slug}/auth/session/`

Probe the authenticated Customer session using opaque Bearer token.

- **Authenticated**: Requires `Authorization: Bearer <opaque-session>`.
- **Tenant-scoped**: `tenant_slug` from URL path must match session's identity tenant.

**Request:**

```
GET /api/customer/shops/main-shop/auth/session/
Authorization: Bearer opaque-session-token
```

**Response (200 OK):**

```json
{
  "authenticated": true,
  "expires_at": "2026-09-17T14:30:00Z"
}
```

> The probe never echoes the credential. It confirms that the exact presented
> opaque session remains valid without returning a Customer ID, identity ID, or
> session token.

**Response (401 Unauthorized) — uniform for all error cases:**

```json
{
  "detail": "Authentication credentials were not provided or are invalid."
}
```

**Error cases (all return 401):**

- Missing or malformed `Authorization` header
- Unknown/never-issued token
- Expired session
- Revoked session
- Cross-tenant session (session's identity tenant != route tenant)

---

## Bearer Authentication Details

### CustomerBearerAuthentication Class

Dedicated DRF authentication class (`apps.customers.authentication.CustomerBearerAuthentication`):

- Accepts only `Authorization: Bearer <opaque-session>`.
- Hashes the bearer token with SHA-256.
- Looks up active, unexpired `CustomerSession` row.
- Requires identity tenant match with route `tenant_slug`.
- Requires verified identity (proof-of-mailbox established).
- Returns generic 401 for any failure mode.

**Not added to global DRF defaults** — attached to the session probe and
authenticated Customer booking/ownership views only. Public guest booking
creation is unauthenticated; guest checkout/status ownership uses the explicit
`X-Booking-Capability` header and never treats a guest capability as a Bearer
session.

---

## Email Delivery

Delivery intent status is one of `PENDING`, `LEASE`, `DELIVERED`,
`SUPERSEDED`, or `PERMANENT_FAILURE`. A newer accepted generation fences older
pending or leased intents. A live lease is identified by a random UUID nonce;
expired leases are recovered by the bounded Celery Beat sweep. `retry_after`
is the retry backoff timestamp and is intentionally separate from
`lease_expires_at`.

### Deep Link Construction

Fixed deep-link base: `barberos-customer://auth/magic-link`

Built URL format:
```
barberos-customer://auth/magic-link?tenant=<encoded-slug>&code=<encoded-code>
```

- Uses `urlsplit()` plus `urlencode()`/`urlunsplit()` so tenant and code are
  encoded query values.
- Validates the configured base is exactly the expected scheme/host/path.
- Rejects bases with query parameters or fragments.
- **No request-controlled host/redirect/base URL.**

### Configuration

Environment variables:

| Variable | Description | Default (dev) | Required (prod) |
|----------|-------------|---------------|-----------------|
| `CUSTOMER_DEEPLINK_BASE` | Deep-link URI scheme | `barberos-customer://auth/magic-link` | Yes |
| `DJANGO_EMAIL_BACKEND` | Email backend class | `locmem` in dev, `smtp` in prod | See below |
| `DJANGO_EMAIL_HOST` | SMTP host | `""` | Yes |
| `DJANGO_EMAIL_PORT` | SMTP port | `587` | Yes |
| `DJANGO_EMAIL_HOST_USER` | SMTP username | `""` | Yes |
| `DJANGO_EMAIL_HOST_PASSWORD` | SMTP password | `""` | Yes |
| `DJANGO_EMAIL_USE_TLS` | Enable TLS | `True` | Yes |
| `DJANGO_EMAIL_USE_SSL` | Enable SSL | `False` | No |
| `DJANGO_DEFAULT_FROM_EMAIL` | Sender address | `noreply@barberos.local` | Yes |
| `DJANGO_CACHE_BACKEND` | Shared throttle cache backend | `locmem` only with debug | `redis` |
| `REDIS_URL` | Shared cache and Celery connection | `redis://localhost:6379/0` | Yes |
| `CELERY_BROKER_URL` | Celery broker | `REDIS_URL` | Yes |

**Development**: Console or locmem backend (no credentials needed).
**Production**: SMTP-compatible environment boundary; all SMTP values from environment only. Set
`DJANGO_CACHE_BACKEND=redis` and a reachable `REDIS_URL`; Django refuses to
start with `LocMemCache` in production rather than silently weakening limits.
Run a Celery worker with the same environment as the backend. If Redis/Celery is
unavailable, dispatch is not retried inline and no SMTP fallback occurs.

### Security

- Raw codes are **never** logged or persisted beyond memory scope.
- Session tokens are **never** logged or persisted beyond memory scope.
- `deliver_magic_link()` uses Django's `send_mail()` through a centralized
  adapter; provider failures are caught internally and never exposed as an
  email-existence signal.
- Delivery configuration and SMTP failures retain the same accepted public
  response as an unknown email; they must be monitored operationally without
  logging the raw code.

> The Expo app does not yet declare the `barberos-customer` scheme or consume
> this deep link. Native scheme configuration, parsing, and SecureStore remain a
> separate Expo task.

---

## Throttling

Two throttle layers on the magic-link request endpoint:

| Scope | Limit | Key |
|-------|-------|-----|
| `customer_magic_link_request` | 5/hour | tenant_slug + IP |
| `customer_magic_link_email` | 3/hour | tenant_slug + SHA-256(normalized email) |

- Raw emails are **never** stored in cache keys.
- Invalid/empty email falls back to IP-only throttling.

Two throttle layers on the magic-link consume endpoint:

| Scope | Limit | Key |
|-------|-------|-----|
| `customer_magic_link_consume_ip` | 10/hour | tenant_slug + IP |
| `customer_magic_link_consume_tenant` | 60/hour | tenant_slug |

The consume endpoint deliberately does not use a code-derived cache key: an
attacker could vary invalid codes to bypass it and create unbounded cache keys.

---

## Domain Model (TASK-CUSTOMER-IDENTITY-010C)

| Model | Purpose |
|-------|---------|
| `CustomerIdentity` | Verified email identity, scoped to tenant |
| `CustomerMagicLink` | One-time code stored as SHA-256 hash |
| `CustomerSession` | Opaque session token stored as SHA-256 hash |
| `CustomerIdentityLink` | Association between verified identity and historical Customer |

---

## Security Considerations

1. **Known/unknown equivalence**: Both known and unknown emails return 202 Accepted. No information leakage about account existence.
2. **One-time codes**: Each magic-link code can only be consumed once (row-level locking + conditional update). A newer issued code supersedes all prior outstanding codes for that identity.
3. **Session rotation**: Consuming a code revokes all prior active sessions for the identity.
4. **Cross-tenant isolation**: Codes and sessions are scoped to their originating tenant.
5. **No PII exposure**: Responses never contain identity IDs, hashes, emails, names, or booking data.
6. **Tenant verification**: All endpoints resolve and validate tenant status (must be active).
