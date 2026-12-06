# Accounts Domain

## User

A **User** is an authenticated identity in BarberOS.

### Purpose

- Represent a person who logs in (email \u2022 password).
- Own Django auth fields (password hash, flags for staff/superuser) via `AbstractBaseUser` + `PermissionsMixin`.
- Email is the unique login identifier.

### Key fields

| Field | Type | Notes |
|-------|------|-------|
| email | unique | Acts as `USERNAME_FIELD`; primary way to identify a user. |
| phone | string | Optional contact field. |
| first_name / last_name | strings | Display name components. |
| is_active | boolean | Can account be used? Does not mean "has tenant access". |
| is_staff | boolean | Grants admin panel access when True. |
| is_superuser | boolean | Grants all permissions (Django internals). |

## TenantMembership

A **TenantMembership** grants a User access to a specific Tenant at a specific Role.

### Purpose

- Model the **many-to-many relationship between Users and Tenants** as an explicit entity so that role and status live on the join record, not on either side.
- A single user may belong to zero or more tenants with different roles per tenant.

### Key fields

| Field | Type | Notes |
|-------|------|-------|
| tenant | FK \u2192 Tenant | On delete: cascade. Unique with `user`. |
| user | FK \u2192 User | On delete: cascade. Unique with `tenant`. |
| role | text choice | OWNER \u2022 MANAGER \u2022 BARBER; **per-tenant** only, not a global user property. |
| status | text choice | ACTIVE \u2022 INVITED \u2022 DISABLED |

### Invariants

- Each (tenant, user) pair can have at most one TenantMembership row (`unique_together` constraint).
- A User without memberships has no tenant access.
- Disabling a membership revokes access without deleting the relationship.

## Separation of concerns

| Concern | Lives in | Why |
|---------|----------|-----|
| Login identity, password hash | `User` | Django auth machinery expects a single user model. |
| Tenant-scoped role + status | `TenantMembership` | Same user can have different roles across tenants; keeping role on the join avoids ambiguity. |

## Implemented Auth Surface

- Login, logout, and current-user endpoints exist under `/api/auth/`.
- Auth is first-party session/cookie based with opaque token semantics, matching the PDF direction.
- JWT/Bearer auth is not the current strategy.
- Runtime tenant access is evaluated from active `TenantMembership` records.

## Deferred

- Registration, invitation flows, and membership management APIs.
- Production trust-boundary hardening for secure cookies/CSRF behind TLS.
- Broader policy engine beyond the current OWNER/MANAGER/BARBER helper layer.
