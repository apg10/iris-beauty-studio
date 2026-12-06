# Services Domain

## ServiceCategory

A **ServiceCategory** groups services within one Tenant.

### Key Fields

| Field | Notes |
|-------|-------|
| tenant | Owning shop. |
| name / description | Category content. |
| sort_order | Admin/customer ordering hint. |
| is_active | Lifecycle flag. |

## Service

A **Service** is one bookable service offered by a Tenant.

### Current Fields

| Field | Notes |
|-------|-------|
| tenant | Owning shop; API ownership comes from `request.tenant`. |
| category | Optional category, same tenant required. |
| name / description | Service content. |
| price / currency | Monetary display and booking inputs. |
| duration_minutes | Required for future slot calculation. |
| buffer_before_minutes / buffer_after_minutes | Booking buffer inputs. |
| booking_policy | Optional FK to BookingPolicy; booking creation must resolve this or the tenant default policy. |
| is_active / sort_order | Lifecycle and ordering. |

## ServiceStaff

**ServiceStaff** links services to eligible staff members.

### Invariants

- `(service, staff_member)` is unique.
- Service and staff member must belong to the same tenant.
- Inactive links remain available for audit/history.

## API Status

`TASK-014A` added tenant-scoped Service Catalog CRUD endpoints under `/api/services/`.

## PDF Alignment Status

- `Service.booking_policy_id` is implemented as nullable/blank with `SET_NULL`.
- BookingPolicy fields/choices are aligned to the PDF ERD.
- `deposit_type=FULL` is semantic full payment and requires `deposit_value=0`.
- Tenant default policy fallback is a future booking-creation concern, not enforced at service catalog creation.
