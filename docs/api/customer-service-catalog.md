# Customer Public Service Catalog

## Endpoint

```text
GET /api/customer/shops/{tenant_slug}/services/
```

This is the first public Customer API contract. It resolves the tenant by its
public slug and does not require an authenticated user or TenantMembership.

## Tenant Boundary

- Only tenants with `status=ACTIVE` are visible.
- The slug is the explicit tenant boundary for this route.
- The route is independent of the session-selected admin tenant.
- Authenticated users with multiple memberships do not need an admin tenant
  selector to read this public catalog.
- Unknown and inactive tenants return `404`.

## Response

```json
{
  "tenant": {
    "slug": "main-shop",
    "name": "Main Shop",
    "timezone": "America/New_York",
    "currency": "USD"
  },
  "locations": [
    {
      "id": 1,
      "name": "Main Shop",
      "timezone": "America/New_York"
    }
  ],
  "services": [
    {
      "id": 1,
      "name": "Classic Cut",
      "description": "A classic haircut.",
      "price": "35.00",
      "duration_minutes": 45,
      "currency": "USD",
      "category_name": "Haircuts"
    }
  ]
}
```

## Locations Array

The `locations` array lists active bookable shop locations for the resolved
tenant. It is present on every successful response (HTTP 200), even when empty.

### Semantics

- **0 active locations** — `"locations": []`. This is not an API error; the
  frontend should treat it as booking unavailable.
- **1 active location** — Returns a single item. Frontend auto-selection is out
  of scope for this contract.
- **2+ active locations** — Returns all active customer-safe locations.
  Frontend explicit selection is out of scope for this contract.

### Eligibility

Only locations where `location.tenant == resolved public tenant` and
`location.is_active == true` are returned.

### Fields

Each location object exposes only customer-safe fields:

| Field | Type | Description |
|-------|------|-------------|
| id | integer | Location primary key |
| name | string | Display name of the shop location |
| timezone | string | IANA timezone name (e.g. `America/New_York`) |

No address, phone, email, internal metadata, tenant_id, staff information,
schedules, or policies are exposed through this endpoint.

### Ordering

Locations are ordered deterministically by `name` ascending, then `id`
ascending. This ensures consistent client-side rendering regardless of query
planning.

## Services Array
Inactive categories do not expose their name. The response does not expose
legal name, contact details, booking policies, buffers, staff assignments,
internal tenant IDs or customer data.

## Explicit Exclusions

This endpoint does not provide authentication, tenant search, availability,
booking creation, payment, customer records, CORS configuration or mobile
session handling. Those require separately reviewed Customer contracts.
