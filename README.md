# Iris Beauty Studio

Iris Beauty Studio is a browser-first beauty booking pilot with:

- a Django multi-tenant booking and payments backend;
- an Expo/React Native customer experience that runs on the web;
- a React/Vite admin dashboard.

## Included pilot capabilities

- Temporary Iris catalog, staff, schedule, and no-deposit demo data.
- Guest booking with an opaque `X-Booking-Capability` token.
- Customer magic-link sign-in for the local browser demo.
- Authenticated and guest booking holds, checkout, and status flows.
- Tenant-scoped availability and booking APIs.
- Admin booking and operations views.

## Project structure

```text
backend/                    Django API and domain services
frontend/customer-mobile/   Expo customer web/mobile client
frontend/admin/             React/Vite admin client
docs/                       API, domain, and ADR documentation
infra/                      Local infrastructure definitions
```

## Local development

Backend commands are documented in `backend/README.md` and the frontend
commands are documented in `frontend/customer-mobile/README.md`.

The browser Customer Bearer session is intentionally a local-demo exception.
Production browser authentication still requires the HttpOnly Secure cookie and
CSRF contract defined by the production architecture. No production credentials
or deployment configuration are included in this repository.

## Pilot status

This repository contains the local browser pilot. Catalog, schedule, payment
policy, production authentication callback behavior, and deployment remain
subject to operator approval.
