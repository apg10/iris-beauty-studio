# Customer Public Staff Listing

## Endpoint

```text
GET /api/customer/shops/{tenant_slug}/staff/
    ?service_id={id}
    &location_id={id}
```

This is a public, anonymous endpoint that resolves the tenant by its public
slug and returns eligible staff for a given service at a given location. No
authentication, session, or TenantMembership is required.

## Query Parameters

| Parameter | Required | Type | Description |
|-----------|----------|------|-------------|
| `service_id` | Yes | integer | Active service belonging to the resolved tenant |
| `location_id` | Yes | integer | Active location belonging to the resolved tenant |

Both parameters must be valid positive integers. Non-integer or missing values
return **400 Bad Request**.

## Tenant Boundary

- Only tenants with `status=ACTIVE` are visible.
- The slug is the explicit tenant boundary for this route.
- Unknown and inactive tenants return **404 Not Found**.
- Authenticated users with multiple memberships do not need an admin tenant
  selector to read this public staff list.

## Eligibility

A staff member is eligible if and only if ALL of the following are true:

1. `staff_member.tenant == resolved public tenant`
2. `staff_member.is_active == true`
3. `staff_member.is_bookable == true`
4. An active `ServiceStaff` relationship exists linking the staff member to the
   requested `service_id`
5. A `StaffLocation` link exists connecting the staff member to the requested
   `location_id`

Staff members that merely belong to the tenant (without meeting all five
criteria) are NOT exposed.

## Response

```json
{
  "service": {
    "id": 1,
    "name": "Classic Cut"
  },
  "location": {
    "id": 2,
    "name": "Downtown"
  },
  "staff": [
    {
      "id": 7,
      "display_name": "Alex",
      "bio": "Expert barber with 10 years of experience.",
      "avatar_url": "https://example.com/avatars/alex.jpg"
    }
  ]
}
```

### Fields

The response contains three top-level keys:

| Key | Type | Description |
|-----|------|-------------|
| `service` | object | Requested service metadata (id, name) |
| `location` | object | Requested location metadata (id, name) |
| `staff` | array | Eligible staff members matching all criteria |

Each staff member exposes only customer-safe fields:

| Field | Type | Description |
|-------|------|-------------|
| `id` | integer | Staff member primary key |
| `display_name` | string | Public-facing name |
| `bio` | string | Optional biography (default: "") |
| `avatar_url` | string | Optional avatar URL (default: "") |

### Excluded Fields

The following are NOT exposed:

- Email, phone, or any contact details
- Linked User / authentication information
- tenant_id
- Internal permissions or role labels
- Payroll data
- Schedules
- Private metadata

## Empty Semantics

When the service and location are valid but no staff members satisfy all
eligibility criteria:

```json
{
  "service": { ... },
  "location": { ... },
  "staff": []
}
```

HTTP **200 OK** is returned with an empty `staff` array. This is NOT a 404.

## Ordering

Staff members are ordered deterministically by `display_name` ascending, then
`id` ascending. This ensures consistent client-side rendering regardless of
query planning.

## Security Notes

- The endpoint is anonymous and public — no authentication required.
- Tenant isolation is enforced at the query level; cross-tenant staff, services,
  or locations are never exposed.
- Only customer-safe fields are serialized; internal model fields are excluded.
- POST, PUT, PATCH, and DELETE methods return **405 Method Not Allowed**.
