# Booking Operator API

This slice exposes the minimal admin booking surface:

- `GET /api/admin/booking-holds/`
- `POST /api/admin/booking-holds/`
- `POST /api/admin/booking-holds/{id}/release/`
- `GET /api/admin/bookings/`
- `GET /api/admin/bookings/?date=YYYY-MM-DD`
- `GET /api/admin/bookings/?staff_id=<id>`
- `GET /api/admin/bookings/?status=<status>`
- `GET /api/admin/bookings/?location_id=<id>`
- `GET /api/admin/bookings/?customer_id=<id>`
- `GET /api/admin/bookings/{id}/`
- `POST /api/admin/bookings/`
- `POST /api/admin/bookings/{id}/cancel/`
- `POST /api/admin/bookings/{id}/check-in/`
- `POST /api/admin/bookings/{id}/start-service/`
- `POST /api/admin/bookings/{id}/complete/`
- `POST /api/admin/bookings/{id}/mark-no-show/`

All endpoints require an authenticated user with an active tenant membership. Writes allow OWNER, MANAGER, and BARBER; BARBER actions are restricted to the linked staff profile.

Booking creation is no-payment/admin only. It returns `409 Conflict` when the effective policy requires a deposit or full payment, and never creates an `AWAITING_PAYMENT` booking without the payment layer. Successful no-deposit creation creates a confirmed Booking, service snapshot, status history, and confirmed hold transactionally. The visible Booking interval excludes buffers; its confirmed hold reserves the buffer-expanded occupied interval. Hold and booking creation revalidate availability after acquiring the staff lock used by availability writes.

Lifecycle actions are backend-owned and append `BookingStatusHistory`. The current supported flow is `CONFIRMED -> CHECKED_IN -> IN_SERVICE -> COMPLETED`, plus guarded `CANCELLED` and `NO_SHOW`. No-show cannot be marked before `start_at`. Payment refunds, reschedule, reassignment, and public customer auth remain future slices.

`BookingHold.payment_id` is nullable and links a hold to the shared Payment layer when the payment-intent flow creates one. The field is read-only in the current hold serializer and validates same-tenant ownership when present.

`GET /api/admin/bookings/?date=YYYY-MM-DD` filters booking list results to bookings whose `start_at` falls within that tenant-local calendar day. The filter keeps the existing tenant scope and BARBER own-staff scope. Invalid date formats return 400. If the tenant timezone is missing or invalid, filtering falls back to UTC.

`GET /api/admin/bookings/?staff_id=<id>` filters booking list results to a tenant-owned staff member. Invalid/non-integer values return 400. Unknown or cross-tenant staff IDs return an empty list. The filter composes with `date`, and BARBER users remain constrained to their own staff profile even when another `staff_id` is requested.

`GET /api/admin/bookings/?status=<status>` filters booking list results by `Booking.Status`. Invalid status values return 400. The filter composes with `date` and `staff_id`, and BARBER users remain constrained to their own staff profile regardless of the status parameter.

`GET /api/admin/bookings/?location_id=<id>` filters booking list results to bookings at a tenant-owned `Location`. Invalid/non-integer values return 400. Unknown or cross-tenant location IDs return an empty list. The filter composes with `date`, `staff_id`, and `status`, and BARBER users remain constrained to their own staff profile.

`GET /api/admin/bookings/?customer_id=<id>` filters booking list results by a tenant-owned `Customer`. Invalid/non-integer values return 400. Unknown or cross-tenant customer IDs return an empty list. The filter composes with `date`, `staff_id`, `status`, and `location_id`, and BARBER users remain constrained to their own staff profile.

`GET /api/admin/bookings/` returns bookings in ascending `start_at` order, using ascending `id` as the deterministic tie-breaker. This ordering is preserved when list filters are applied.

All booking read responses (list and detail) include a `customer_display_name` string field that joins the Customer's `first_name` and `last_name` (ignoring blank parts). When both names are empty, the value is `Customer #<customer_id>`. The field does not expose email, phone, notes, counters, or spending data. It is read-only.

All booking read responses (list and detail) include a `staff_display_name` string field that uses `StaffMember.display_name`. When display_name is empty or whitespace-only, the value is `Staff #<staff_member_id>`. The field does not expose linked User fields, bio, avatar, role_label, or other staff data. It is read-only.

`confirm_paid_booking_hold()` is the domain service for payment-backed confirmation. It requires an ACTIVE, non-expired hold with a same-tenant linked `Payment` whose context is `BOOKING`, whose context id references the hold, and whose status is `SUCCEEDED`. It revalidates conflicts transactionally, creates the visible Booking interval excluding service buffers, creates the BookingService snapshot, appends BookingStatusHistory, and marks the hold CONFIRMED. Stripe `payment_intent.succeeded` webhook processing now calls this service for booking-context payments.
