# Customer Public Availability

## Endpoint

```text
GET /api/customer/shops/{tenant_slug}/availability/
```

Required query parameters:

| Parameter | Description |
|---|---|
| `service_id` | Active service belonging to the public tenant. |
| `location_id` | Active location belonging to the public tenant. |
| `date` | Local calendar date in strict `YYYY-MM-DD` format. |

Optional query parameter:

| Parameter | Description |
|---|---|
| `staff_id` | Filter slots to a single eligible staff member (see **Selected-Barber Invariant** below). |

The endpoint is anonymous and read-only. It does not create a booking or hold;
the future hold endpoint must revalidate the selected slot transactionally.

## Tenant and Eligibility Boundary

- Tenant is resolved only by `tenant_slug` and must be `ACTIVE`.
- Service and location must be active and belong to that tenant.
- Staff must be active and bookable.
- Staff must have an active `ServiceStaff` link for the service and a
  `StaffLocation` assignment for the requested location.
- Cross-tenant resources are not exposed and return `404`.

## Response

```json
{
  "tenant": {
    "slug": "main-shop",
    "name": "Main Shop"
  },
  "location": {
    "id": 1,
    "name": "Main Location",
    "timezone": "America/New_York"
  },
  "service": {
    "id": 1,
    "name": "Classic Cut",
    "duration_minutes": 45,
    "price": "35.00",
    "currency": "USD"
  },
  "date": "2030-01-07",
  "slots": [
    {
      "start_at": "2030-01-07T14:00:00Z",
      "end_at": "2030-01-07T14:45:00Z",
      "staff_member_id": 7
    }
  ]
}
```

`start_at` and `end_at` are timezone-aware ISO 8601 instants. The current DRF
representation normalizes them to UTC (`Z`); the requested date and schedule
are interpreted in the location's IANA timezone.

Slots are sorted by start instant and then `staff_member_id`. A concrete staff
assignment is returned so the later hold request cannot silently change the
selected barber. No staff display name, contact data, tenant internal ID,
policy, payment, or customer data is exposed.

## Availability Rules

The backend applies the shared availability contract:

- Active weekly schedules and schedule breaks.
- Location closures and staff/location blocked time.
- Service duration and before/after buffers.
- Blocking bookings: `AWAITING_PAYMENT`, `CONFIRMED`, `CHECKED_IN`,
  `IN_SERVICE`, and `COMPLETED`.
- Active, non-expired holds and confirmed holds linked to blocking bookings.
- Historical booking-service buffer snapshots when expanding existing bookings.
- Half-open overlap semantics: `[start_at, end_at)`.
- Location timezone and fail-closed DST handling.
- Slots that have already started are omitted.

If no eligible staff or no valid slot exists, the endpoint returns `200` with
an empty `slots` array and the validated tenant/location/service context.

## Optional staff_id Parameter

### Behavior When Omitted (Default)

When `staff_id` is **not** provided, the endpoint preserves the existing
multi-staff behavior:

- Availability is calculated for **all eligible staff** matching the service
  and location.
- Slots are returned across all eligible staff members.
- The response shape is unchanged — no new fields or arrays are added.
- All existing tests remain green.

### Behavior When Provided

When `staff_id` **is** provided, availability is calculated **only for that
exact staff member**:

- Every returned slot satisfies `slot.staff_member_id == requested staff_id`.
- The staff member must pass **all eligibility rules** used by general
  availability:
  - `staff.tenant == resolved public tenant`
  - `staff.is_active == true`
  - `staff.is_bookable == true`
  - Active `ServiceStaff` relationship to the requested service
  - `StaffLocation` assignment to the requested location

### Selected-Barber Invariant

When a customer selects a barber via `staff_id`, every slot in the response
**always belongs to that selected barber**. The endpoint never:

- Returns another staff member's slots as fallback.
- Silently ignores an invalid `staff_id`.
- Changes the response shape (no top-level staff array, no display name, no
  new metadata).

The public staff listing endpoint (`GET /api/customer/shops/{tenant_slug}/staff/`)
is the authoritative source for barber display metadata.

## Staff_id Validation and Error Responses

| Condition | Status Code | Response |
|---|---|---|
| `staff_id` present but non-integer (e.g., `"abc"`, `"3.14"`) | `400` | `{"detail": "staff_id must be a valid integer."}` |
| Unknown staff ID (no row exists) | `404` | `{"detail": "The requested staff member is not eligible for this service and location."}` |
| Cross-tenant staff | `404` | Same as above |
| Inactive staff (`is_active == false`) | `404` | Same as above |
| Non-bookable staff (`is_bookable == false`) | `404` | Same as above |
| Staff not assigned to requested service | `404` | Same as above |
| Staff not assigned to requested location | `404` | Same as above |
| Inactive `ServiceStaff` link | `404` | Same as above |
| Valid eligible staff with no schedule/slots | `200` | `{"slots": []}` (empty array) |

## Errors and Security

- Missing or malformed query parameters: `400`.
- Unknown, inactive, or cross-tenant tenant/service/location: `404`.
- Invalid location timezone: `503` and no UTC fallback.
- `POST` and other mutation methods: `405`.
- No authentication, cookies, CSRF tokens, tenant IDs, payments, or booking
  side effects are used by this endpoint.
