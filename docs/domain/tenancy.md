# Tenancy Domain

## Tenant

A **Tenant** represents a barber shop or business that uses BarberOS.

### Purpose

- Isolate all data by tenant (each shop owns its locations, staff, customers, bookings, etc.).
- Store business metadata: legal name, contact info, timezone, currency.
- Track lifecycle status: ACTIVE, SUSPENDED, ARCHIVED.

### Key fields

| Field | Type | Notes |
|-------|------|-------|
| slug | unique string | Generated from name; must be globally unique within the system. |
| status | text choice | ACTIVE \u2022 SUSPENDED \u2022 ARCHIVED |
| timezone | IANA name | Used for all datetime rendering when not overridden by Location. |
| currency | ISO 4217 | e.g. USD, EUR. |

## Location

A **Location** is a physical branch belonging to one Tenant.

### Purpose

- Represent individual shop locations / branches under a Tenant.
- Store per-location overrides (address, phone, timezone) and active/inactive state.

### Key fields

| Field | Type | Notes |
|-------|------|-------|
| tenant | FK \u2192 Tenant | On delete: cascade. A location always belongs to exactly one tenant. |
| name | string | Branch name (e.g. "Downtown"). |
| is_active | boolean | When false the location cannot accept new bookings. |

## Strict tenant isolation rule

Every domain model that holds operational data **MUST** either:

1. Be a direct child of Tenant (owned directly by the shop), or
2. Depend on another tenant-scoped model for its foreign key path to Tenant.

Cross-tenant data access (reading, querying, linking) is **never** allowed outside of explicitly documented global lookups (e.g. service catalog). This rule prevents accidental data leakage between tenants.

## Deferred

The following are intentionally **not** yet implemented in this block (moved to later tasks):

- Tenant-aware serializers
- View-level permission decorators (`@require_tenant_role`)
- Production trust boundary resolution (subdomain/session-based, not just `X-Tenant-ID`)
- Automatic scope injection on every ORM query (TASK-012+)

**Completed in TASK-007:**
- ✅ Request middleware that resolves `current_tenant`
- ✅ Query-set level filtering helpers (`scoped_by_tenant()`, `safe_location_get()`)
