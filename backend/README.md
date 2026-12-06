# BarberOS Backend

Modular Django SaaS backend for BarberOS.

## Purpose

The backend provides multi-tenant shop management, availability scheduling, booking workflows, payment processing, and role-based access control through a stateless API / Gunicorn deployment. It exposes REST APIs consumed independently by the Customer PWA and Admin PWA builds served via Nginx.

## Modular App Layout

All business domains live under `backend/apps/`:

| App | Responsibility |
|---|---|
| `tenants` | Shop multi-tenancy and shop-level configuration |
| `accounts` | Authentication and user accounts |
| `staff` | Staff roles, schedules, and permissions |
| `customers` | Customer profiles (tenant-scoped; shared across Booking/Commerce domains) |
| `services` | Service catalogue and pricing |
| `availability` | Appointment slots and slot management |
| `bookings` | Booking lifecycle state machine |
| `payments` | Payment state, transactions, Stripe webhooks |
| `catalog` | Shop-level content catalog |
| `inventory` | Tool and product inventory per shop |
| `carts` | Session and persistent cart state |
| `orders` | Order placement, fulfillment tracking |
| `promotions` | Coupons, discounts, loyalty promotions |
| `notifications` | Email, SMS, push notification delivery |
| `analytics` | Shop-level analytics and reporting |
| `admin_api` | Aggregated API surfaces for the Admin PWA |

## Design Principles

- **Domain logic lives outside thin views.** Views should be thin; business rules must live in models, services, or domain managers.
- **Tenancy is backend-authoritative.** Every shop-scoped query must scope by tenant ID. This is a hard requirement for all future development.
- **Booking and Order are separate aggregates.** Bookings represent appointments; Orders represent completed transactions. They are not the same entity.
- **Customer is tenant-scoped and shared** across the Booking and Commerce domains, not cross-tenant.

## Health Endpoints

The backend exposes the following endpoints for container orchestration:

| Endpoint | Purpose |
|---|---|
| `GET /healthz/` | Liveness probe — returns 200 always (no dependency checks). |
| `GET /readyz/` | Readiness probe — verifies PostgreSQL and Redis connectivity. |

## Local Services

Local development uses Docker Compose for:

- **PostgreSQL** (`postgres:16-alpine`) on port 5432
- **Redis** (`redis:7-alpine`) on port 6379

Start with: `docker compose up -d postgres redis`

## Current Implementation Status

Implemented backend foundation includes:

- Health/readiness endpoints (`/healthz/`, `/readyz/`)
- Pytest configuration and health endpoint tests
- Docker Compose local services (PostgreSQL, Redis)
- Tenant and Location models
- Custom User and TenantMembership models
- Tenant request context middleware and tenant query helpers
- RBAC helper functions and tenant-owned object permission helper
- StaffMember and StaffLocation models
- Service catalog models and tenant-scoped CRUD API
- PDF-aligned BookingPolicy model
- Availability foundation models, pending PDF schema alignment

Before feature work beyond the service catalog, resolve the corrective blockers tracked in `ai_context/AUTONOMOUS_TASK_QUEUE.md`.

## Useful Commands

```bash
# Django checks
../.venv/bin/python manage.py check

# Run tests
DJANGO_ALLOW_TEST_DB=1 ../.venv/bin/python -m pytest -q

# Start local services
docker compose up -d postgres redis
```

See `docs/architecture/backend.md` for architectural notes and `docs/architecture/local-development.md` for local setup details.
