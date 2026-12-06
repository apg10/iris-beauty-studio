# Customer

`Customer` is a tenant-scoped profile shared by Booking and Commerce.

- `user` is optional so guest bookings can exist without an account.
- The same authenticated user may have one customer profile per tenant.
- Email and phone are not globally unique and may be reused across tenants.
- Historical counters and `total_spent` are backend-owned aggregates.
- Booking and payment workflows update those aggregates in their own tasks.
