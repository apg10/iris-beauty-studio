# Availability Domain

Availability is owned by the backend and follows the frozen PDF ERD.

## Models

- `StaffSchedule`: tenant-scoped weekly working window for one staff member at one required location, using integer `weekday` values `0-6`.
- `ScheduleBreak`: one break window inside a staff schedule, with optional `label`. Multiple breaks per schedule are allowed.
- `BlockedTime`: tenant/location block from `start_at` to `end_at`, optionally scoped to one staff member, with required `created_by` protected from deletion.
- `LocationClosure`: tenant/location closure from `start_at` to `end_at`.

## Rules

- Schedule and date-time ranges must be positive.
- Staff and location references must belong to the same tenant as the availability record.
- Split shifts are represented by multiple `StaffSchedule` rows for the same staff, location, and weekday.
- Location-wide unavailability uses `LocationClosure`; staff or operational blocks use `BlockedTime`.

## ARCH-003 Availability Contract

- `Location.timezone` is the authority for converting between stored aware datetimes and local working days. Tenant timezone is not used for slot calculation when a location timezone exists.
- All availability and booking overlap checks use half-open intervals: `[start_at, end_at)`. Touching intervals do not overlap.
- Customer-visible booking intervals exclude service buffers. Occupied intervals include `buffer_before_minutes + service duration + buffer_after_minutes` and are the only intervals used for blocker/conflict checks.
- `StaffSchedule.start_time` and `end_time` are local wall-clock times in `Location.timezone`. Multiple active schedules for the same staff/location/weekday are valid split shifts and are evaluated independently.
- `ScheduleBreak` removes local wall-clock time from its parent schedule only.
- `LocationClosure` blocks every staff member at the matching tenant/location. `BlockedTime` blocks either every staff member at the location when `staff_member` is null, or one matching staff member when set.
- Blocking booking statuses are `AWAITING_PAYMENT`, `CONFIRMED`, `CHECKED_IN`, `IN_SERVICE`, and `COMPLETED`. `CANCELLED`, `NO_SHOW`, and `EXPIRED` do not block.
- Booking holds block only when `ACTIVE` and not expired, or when `CONFIRMED` and linked to a blocking booking.
- Staff-location booking eligibility requires an active `StaffLocation` assignment for the selected staff/location. A schedule alone does not authorize booking a staff member at a location.
- Availability callers must query blockers using overlap semantics, not same-day equality: `start_at < range_end AND end_at > range_start`.
- DST behavior is fail-closed: generated slots must round-trip through the location IANA timezone. Nonexistent local times during spring-forward are omitted; ambiguous fall-back times remain distinguishable by their aware offsets/fold and are compared as aware datetimes.
- Hold creation and availability writes coordinate on staff row locks. A hold must revalidate schedules, breaks, closures, blocked times, bookings, and holds after acquiring the same staff lock used by schedule/blocking writes. Location-wide availability writes lock all active bookable tenant staff assigned to that location before mutating the blocker.
- PostgreSQL exclusion constraints for overlap hardening remain deferred; the current contract is transaction plus row-lock coordination and tests.
