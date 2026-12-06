# Staff Domain

## StaffMember

A **StaffMember** is an operational staff profile scoped to one Tenant.

### Purpose

- Represent a person who can appear in shop operations and optionally be bookable.
- Keep operational display data separate from the login `User` identity.
- Allow staff without a user account by keeping `user` nullable.

### Key Fields

| Field | Notes |
|-------|-------|
| tenant | Owning shop; all staff queries must be tenant-scoped. |
| user | Optional FK to `User`; one staff profile per tenant/user when present. |
| display_name | Operational name shown in admin/customer flows. |
| bio / avatar_url / role_label | Profile metadata. |
| is_bookable | Whether the staff member can be assigned to appointments. |
| is_active | Lifecycle flag. |

## StaffLocation

A **StaffLocation** links a StaffMember to one physical Location.

### Invariants

- `(staff_member, location)` is unique.
- Only one primary location is allowed per staff member.
- The PDF expects staff/location support before availability and booking workflows consume schedules.

## Pending Alignment

- Availability schema still needs PDF alignment before scheduling APIs consume StaffMember schedules.
