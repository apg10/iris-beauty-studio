# Admin Day View Browser Contract Readiness

**Date:** 2026-09-09
**Task:** TASK-UI-001A
**Scope:** Existing contracts and missing prerequisites only; no frontend or deployment implementation approved.
References below are relative to the repository root. Source inspection is not production/browser verification.

## 1. Frontend State - Missing

- `frontend/admin` and `frontend/customer` contain only `.gitkeep`; neither has package.json, Vite configuration, React source or build/test tooling.
- No runnable Admin PWA, API client, routing, login form or Day View exists.

## 2. Session and CSRF - Implemented Backend Contract

- Django DB-backed sessions use an HttpOnly session cookie. Secure defaults to `not DEBUG`, SameSite defaults to Lax; both are environment-overridable. Deployed values are unverified (`backend/config/settings.py:56-73`).
- `GET /api/auth/csrf/` returns `200 {"csrf_token": "..."}` and issues the CSRF cookie via `get_token()`; the view is AllowAny, without its own csrf_protect decorator (`backend/apps/accounts/views.py:81-87`).
- `POST /api/auth/login/` accepts email/password and returns `201 {message, user_id, email}` on success. Login and logout explicitly enforce CSRF (`backend/apps/accounts/views.py:26-78`).
- Send the returned token in `X-CSRFToken` for unsafe requests, with the matching browser cookies. A cookie alone is insufficient; an HTML form instead needs `csrfmiddlewaretoken`. Do not assume Axios inserts the correct header automatically.
- Django login rotates the CSRF secret: refresh the token after successful login, e.g. GET `/api/auth/csrf/` again before tenant selection/logout. No JWT, bearer token or localStorage authentication storage is needed.
- `GET /api/auth/me/` returns identity plus memberships; auth `user_id` and membership `tenant_id` are explicitly strings, not UUIDs. The identity endpoint does not return the currently resolved tenant or its timezone (`backend/apps/accounts/views.py:90-118`).
- HTTP tests cover login rejection without a token, acceptance with `HTTP_X_CSRFTOKEN`, and unauthenticated identity rejection (`backend/tests/test_accounts_auth.py:37-55,103-107`). They do not prove a complete browser journey.

## 3. Tenant Resolution - Implemented Backend Contract

- `POST /api/preferences/tenant/` takes `{"tenant_id": 123}` in the body; success is `200 {"tenant_id": 123}`. There is no ID path segment (`backend/apps/tenants/urls.py:13-22`, `backend/apps/tenants/views.py:42-81`).
- Selection requires an ACTIVE membership and ACTIVE tenant. Invalid/non-positive IDs return 400; unavailable membership/tenant returns 404 with a `detail` message.
- The selected ID is stored server-side as `selected_tenant_id` in the Django session, not in a separate client-controlled selector cookie.
- With `DEBUG=False`, resolution tries configured Host-derived context, then session selection, then a single active membership. Multiple active memberships without a hint yield 409; selection is not mandatory on every login (`backend/apps/tenants/middleware.py:86-177`).
- Resolved context always requires an active membership and ACTIVE tenant. An unavailable explicit hint fails closed; it does not switch to another tenant. The ambiguity count itself counts active memberships before checking tenant status.
- `X-Tenant-ID` / `X-Subdomain` hints are DEBUG-only. DEBUG defaults to True in source, so production behavior requires verified configuration. Host suffix settings default to empty; subdomains are optional (`backend/config/settings.py:19,75-78`).
- Identity, CSRF, logout and tenant selection bypass tenant ambiguity; health/readiness paths also bypass it (`backend/apps/tenants/middleware.py:41-50,206-213`).
- Tests cover selector success, session persistence and unavailable tenants, not only the 409 branch (`backend/tests/test_tenant_selection_api.py:35-74`). No identity -> selection -> booking-list browser E2E was verified.

## 4. Booking Read Shape and Card Mapping

Mounted GET `/api/admin/bookings/` returns a plain JSON array; GET `/api/admin/bookings/{id}/` returns one object, with no pagination envelope (`backend/config/urls.py:18`, `backend/apps/bookings/urls.py:8-13`).
The read serializer exposes 23 top-level fields (`backend/apps/bookings/views.py:239-305`):

| Fields | JSON type / notes |
|---|---|
| `id`, `tenant_id`, `location_id`, `customer_id`, `staff_member_id` | Integer IDs, not UUIDs |
| `created_by_user_id` | Integer or null |
| `status` | Booking.Status string |
| `created_by_type` | CUSTOMER, ADMIN or BARBER |
| `start_at`, `end_at`, `created_at`, `updated_at` | ISO-8601 datetime strings |
| `total_duration_minutes` | Integer |
| `subtotal_amount`, `deposit_required_amount`, `deposit_paid_amount`, `remaining_amount` | Decimal strings, not JSON numbers |
| `currency` | Currency-code string |
| `booking_policy_snapshot` | JSON object; do not invent a policy-name field |
| `customer_display_name`, `staff_display_name` | Strings; documented ID-based fallbacks, no email/phone/User fallback |
| `services` | Array of service_id (integer), service_name_snapshot (string), price_snapshot (decimal string), duration_minutes_snapshot and buffer_before/after_minutes_snapshot (integers) |
| `payment_summary` | paid_amount and remaining_amount (decimal strings), currency (string), payment_status_summary (PAID / PARTIALLY_PAID / UNPAID) |

- Card mapping: time range <- start/end; customer/staff labels <- display names; service label <- service snapshots; status badge <- status; balance label <- payment_summary and currency. Financial state remains backend-owned.
- Existing filters: `date`, `staff_id`, `status`, `location_id`, `customer_id`. Results order by `start_at`, then `id` ascending (`backend/apps/bookings/views.py:317-378`, `backend/apps/bookings/models.py:266-267`).
- Existing early returns for unknown staff/location/customer IDs can skip validation of later parameters; do not claim every malformed filter combination returns 400.
- Tenant scoping and BARBER own-staff scoping remain backend-owned. New display-field tests cover OWNER reads; do not imply dedicated BARBER tests for those fields (`backend/tests/test_booking_api.py:1481-1609`).
- Relationship joins avoid customer/staff N+1 queries, but `payment_summary` still aggregates Payment once per booking (`backend/apps/bookings/views.py:280-305,321`). Optimization is outside this task.

## 5. Date and Timezone Source - Implemented

- `Tenant.timezone` exists in model and migration with default UTC (`backend/apps/tenants/models.py:16-20`, `backend/apps/tenants/migrations/0001_initial.py:16-24`). Production migration state/data quality is unverified.
- After context resolves, GET `/api/tenant/settings/` returns a singleton object including `id`, `timezone`, `currency`; active members including BARBER can read it (`backend/apps/tenants/urls.py:16-22`, `views.py:16-31,104-118`, `serializers.py:52-75`).
- `date` selects bookings whose `start_at` is in [tenant-local midnight, next midnight). Invalid/empty tenant timezone falls back to UTC. It is not an interval-overlap query, browser-local day, or Location.timezone query (`backend/apps/bookings/views.py:322-334`).
- Proposed UI behavior: obtain tenant settings before choosing the tenant-local date/display zone; do not derive that date from browser UTC conversion. This UI behavior is not implemented.

## 6. Browser Origin - Decision Pending

- Same-origin fetch sends cookies by default. Cross-origin fetch needs `credentials: "include"`, compatible cookie settings, credentialed CORS and valid CSRF origin handling; include credentials for the CSRF bootstrap too.
- No frontend proxy/API-origin configuration or CORS middleware exists here. A localhost Vite server is not automatically cookie/CSRF-compatible just because DEBUG is True; origins include port numbers.
- Same-origin Admin/API is the recommended option for discussion, not an approved configuration. No proxy, CORS, DNS, TLS or deployment edits are authorized by this note.
- Refresh CSRF after login and handle expiry explicitly; no end-to-end browser test has verified this sequence.

## 7. Error and View States

| State | Existing HTTP contract / evidence |
|---|---|
| Unauthenticated or expired session | Protected session APIs reject with 403, not an automatic 302 login redirect (`backend/tests/test_accounts_auth.py:103-107`; booking permission in `backend/apps/bookings/views.py:43-52`) |
| Login invalid credentials | 401; CSRF failure is 403 (`backend/tests/test_accounts_auth.py:28-55`) |
| Authenticated but missing/denied tenant permission | 403 from endpoint permission; middleware leaves context unset |
| Ambiguous tenant context | 409 `{error: "multiple_tenant_selection_required", message: "Select one tenant before using scoped APIs."}`; no `detail` key (`backend/apps/tenants/middleware.py:206-213`) |
| Invalid standalone booking filter | 400 field validation errors (`backend/apps/bookings/views.py:322-375`); composition caveat above |
| Unknown/cross-tenant staff, location or customer filter | 200 `[]` by source inspection; not every combination has a dedicated HTTP test |
| No matching bookings | 200 `[]` by queryset/list serialization; empty-state UI is missing |
| Missing/inaccessible booking detail | 404 from scoped retrieve |
| Invalid/unavailable tenant selection | 400/404 with `detail` (`backend/apps/tenants/views.py:46-74`) |
| Loading/network failure | Browser states, no HTTP status; UI is missing |

Proposed client handling: distinguish ambiguous context, expired identity, denied access and CSRF errors; a 403 alone does not mean logout. Preserve money as decimal strings and display backend status with text, not color alone.

## 8. Staff Options - Missing, Not a First-List Blocker

- No dedicated staff-list/options route is mounted in `backend/config/urls.py:10-22`. Booking rows expose assigned staff IDs/names, not a complete roster; `/api/auth/me/` memberships are not staff options.
- A first read-only date list can omit the staff dropdown. A complete selector requires a separately scoped API decision; do not fabricate or mount an endpoint here.

## 9. One Next Implementation Slice - Proposed

**TASK-UI-001B: Admin React/Vite scaffold only.** Create a runnable Admin shell with an agreed package manager/template and minimal build/test checks. No login, tenant selection, API calls, Day View, PWA caching, network proxy or deployment changes in that slice.

Before execution, agree template/language/package manager versions. Keep the frozen React + Vite architecture. Browser-origin/API integration requires a later explicit decision and cloud review before related configuration/auth edits. Login, tenant selection and the read-only date list should be separate subsequent slices, not three screens in one task.
