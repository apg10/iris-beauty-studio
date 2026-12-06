# Backend Architecture

BarberOS backend is a **modular monolith** built on Django + Django REST Framework. All business domains are decoupled as independent Django apps under `backend/apps/`.

## Modular Monolith Structure

```
backend/
├── config/          # Django project settings (ASGI, WSGI, URLs, settings)
├── apps/            # Domain-driven app packages
│   ├── tenants/     # Shop tenancy and shop-level config
│   ├── accounts/    # User accounts and auth
│   ├── staff/       # Staff roles, schedules, permissions
│   ├── customers/   # Customer profiles (tenant-scoped; shared across Booking/Commerce domains)
│   ├── services/    # Service catalogue and pricing
│   ├── availability/# Appointment slots and slot management
│   ├── bookings/    # Booking lifecycle state machine
│   ├── payments/    # Payment state, transactions, Stripe webhooks
│   ├── catalog/     # Shop-level content catalog
│   ├── inventory/   # Tool and product inventory per shop
│   ├── carts/       # Cart state (session + persistent)
│   ├── orders/      # Order placement and fulfillment tracking
│   ├── promotions/  # Coupons, discounts, loyalty programs
│   ├── notifications/# Email, SMS, push notification delivery
│   ├── analytics/   # Shop-level analytics and reporting
│   └── admin_api/   # Aggregated API surfaces for Admin PWA
├── tests/           # Test package
├── manage.py
└── pyproject.toml
```

## App Domain Responsibilities

| App | Domain | Authority |
|---|---|---|
| `tenants` | Multi-tenant shop isolation | **Enforcement anchor** |
| `accounts` | Authentication, profiles | Shared with Customer/Admin |
| `staff` | Staff management per shop | Backend |
| `customers` | Customer profiles | **Tenant-scoped; shared across Booking/Commerce** |
| `services` | Service catalogue, pricing | Backend |
| `availability` | Appointment slots | Backend |
| `bookings` | Booking state machine | **Backend-authoritative** |
| `payments` | Payment state, transactions | **Backend-authoritative** |
| `catalog` | Shop content catalog | Backend |
| `inventory` | Stock management per shop | Backend |
| `carts` | Cart state | Shared concept |
| `orders` | Order lifecycle | **Separate aggregate from Bookings** |
| `promotions` | Coupons and loyalty | Backend |
| `notifications` | Multi-channel delivery | Backend |
| `analytics` | Reporting dashboards | Backend |
| `admin_api` | Admin PWA APIs | Aggregation layer |

## Critical Architecture Notes

- **Booking and Order are separate aggregates.** A booking is an appointment. An order is a completed transaction. They have distinct lifecycles and must not be conflated in models or queries.
- **Customer is tenant-scoped and shared across Booking/Commerce domains.** Customer has `tenant_id`; it is not cross-tenant. Tenant isolation for all tenant-scoped data is strict.
- **Payment state is backend-authoritative.** All payment reconciliation, refund tracking, and transaction history reside solely in the backend.
- **Tenant isolation must be enforced in all future querysets.** Every queryset scoped to shop-level data MUST filter by tenant ID. This is non-negotiable for data security and multi-tenancy correctness.

## Deployment Model

Backend is a stateless Django/Gunicorn API. Customer/Admin React builds are independent and served separately, typically by Nginx — not by Django. Docker Compose handles local development; Kubernetes handles staging and production.
