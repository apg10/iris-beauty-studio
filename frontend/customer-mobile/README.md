# Iris Beauty Studio Customer Web

Mobile-first customer storefront rendered in phone browsers with **Expo SDK 57**,
React Native Web, and the existing Django customer APIs. Native Android packaging
is intentionally deferred until the browser experience is complete.

## Quick Start

```bash
cd frontend/customer-mobile
npm install
npm run web -- --host lan --port 8082
```

Open `http://localhost:8082` on the development computer. To test from a phone
on the same LAN, open `http://<computer-lan-ip>:8082` in the phone browser.

## Configuration

Copy `.env.example` to `.env.local` and adjust the values for your environment:

```bash
cp .env.example .env.local
```

| Variable | Description | Example |
|---|---|---|
| `EXPO_PUBLIC_API_ORIGIN` | Base URL of the Django server (no trailing slash) | `http://192.168.1.100:8000` |
| `EXPO_PUBLIC_TENANT_SLUG` | Public tenant slug for the service catalog | `main-shop` |

### Phone Browser Note

When testing from a phone browser, **do not use `localhost`** for
`EXPO_PUBLIC_API_ORIGIN`. The phone cannot resolve `localhost` to the
development computer. Use a LAN-reachable address instead, for example
`http://192.168.1.100:8000`, and allow the matching browser origin in the local
Django CORS configuration.

## What This App Does

- Reads the **public service catalog** from
  `GET /api/customer/shops/{tenant_slug}/services/`
- Loads date-specific availability from the backend.
- Guides the customer through service, location, nail-technician, date, and
  time selection.
- Creates an anonymous customer booking hold with a capability token.
- Supports the local browser demo's Customer magic-link code entry and opaque
  Bearer session booking flow.
- Supports the current hosted checkout and booking-status polling flow.
- Displays loading, empty, error, retry, expired, confirmed, and reconciliation
  states.
- The Iris Beauty Studio pilot catalog is expected to provide the categories
  **Uñas**, **Spa**, and **Maquillaje** from the API; services and prices remain
  backend/catalog data rather than frontend constants.
- Uses the Iris Beauty Studio Premium Contemporary visual language.
- Opens with a storefront home surface with hero content, category chips for
  **Uñas**, **Spa**, and **Maquillaje**, featured API-backed service cards, and
  bottom navigation for **Inicio**, **Servicios**, **Mi reserva**, and **Perfil**.
- Service details show the API-provided description, price, and duration before
  the existing single-service booking flow is started.
- **Perfil** can request a Customer magic link, accept the one-time code
  manually in the browser, probe the session, and clear the local session.
  Authenticated holds use the Customer-owned route; guest holds remain
  capability-token based.

## Known Limitations

- The tenant slug is configured through an environment variable; there is no
  in-app tenant selector.
- The current online checkout is Stripe-shaped/test-mode and is not yet the
  Iris-specific manual-payment flow.
- Nequi/Bre-B is not integrated.
- Service durations, business hours, staff, booking policy, and production
  catalog data must be configured in the backend.
- The local Iris demo currently uses temporary demo durations, `Técnica Demo`,
  Monday–Saturday 09:00–17:00 availability, and a no-deposit demo policy.
- Physical station/resource capacity is not part of the MVP.

## API Contract

The app calls these public customer endpoints:

```
GET /api/customer/shops/{tenant_slug}/services/
GET /api/customer/shops/{tenant_slug}/availability/
POST /api/customer/shops/{tenant_slug}/bookings/hold/
POST /api/customer/shops/{tenant_slug}/booking-holds/
POST /api/customer/shops/{tenant_slug}/bookings/hold/{hold_id}/pay/
GET /api/customer/shops/{tenant_slug}/bookings/hold/{hold_id}/status/
```

- Public catalog and availability requests use plain GET requests with
  `credentials: "omit"`.
- Guest booking requests use idempotency keys and keep the capability token in
  request headers, not URLs or bodies.
- Authenticated browser-demo booking requests use only
  `Authorization: Bearer <opaque-session>` and omit guest capability headers.
- The local browser exception stores the opaque session in `sessionStorage`,
  keyed by API origin and tenant. It is not the production auth contract:
  production browser auth must still align with the master architecture's
  HttpOnly Secure cookie and CSRF requirements.
- Response shapes are validated locally without external dependencies.
- In-flight requests are aborted on component unmount.
- Requests time out after 10 seconds and expose retryable network errors.

## Verification

```bash
npx expo config --type public
npx tsc --noEmit
npm ci --dry-run
```

## Tech Stack

| Package | Version | Purpose |
|---|---|---|
| expo | ~57.0.21 | Expo web toolchain |
| expo-status-bar | ~57.0.1 | Status bar control |
| react | 19.2.3 | UI framework |
| react-dom | 19.2.3 | Browser rendering |
| react-native | 0.86.3 | Cross-platform primitives |
| react-native-web | ^0.21.2 | React Native Web rendering |
| typescript | ~6.0.3 | Type checking |

## Files Changed in This Project

| File | Purpose |
|---|---|
| `App.tsx` | Main booking flow — catalog, availability, holds, checkout, and status |
| `src/api/customerCatalog.ts` | Public catalog API helper with validation |
| `.env.example` | Environment variable template |
| `package.json` | Expo scaffold dependencies |
| `app.json` | Expo config (name, slug, platforms) |
| `tsconfig.json` | TypeScript config |

## Explicit Exclusions

- No production auth or tenancy configuration changed
- No database or migrations touched by the customer web auth slice
- No Docker or deployment files modified
- Local web CORS is exact-origin, credentials-disabled, and limited to the
  customer API namespace; production origins are not added
- The Admin API proxy is for local Vite development only
- No secrets or credentials accessed
- The existing `frontend/customer` directory is untouched
- The existing `frontend/admin` directory was rebranded in the companion
  Admin slice; no Admin backend or API contract was changed
- Native Android/iOS packaging is deferred until the web storefront is accepted
