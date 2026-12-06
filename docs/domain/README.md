# Domain

Domain-driven design artefacts for BarberOS.

## Contents

- Aggregate definitions (Shop, Service, Booking, AppointmentSlot, Customer, StaffMember)
- Business rules and invariants
- Event catalogue for domain events

## Implemented Domain Notes

- `accounts.md` - User and TenantMembership.
- `tenancy.md` - Tenant and Location.
- `staff.md` - StaffMember and StaffLocation.
- `services.md` - ServiceCategory, Service, and ServiceStaff.
- `availability.md` - StaffSchedule, ScheduleBreak, BlockedTime, and LocationClosure.
- `customers.md` - Tenant-scoped Customer profiles shared by Booking and Commerce.
- `bookings.md` - Booking, BookingService, BookingStatusHistory, and BookingHold schema foundation.
- `payments.md` - Payment, Refund, and WebhookEvent schema foundation.

Commerce and notification domain docs remain future work.
