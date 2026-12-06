"""Periodic Celery task for expiring booking holds."""

from celery import shared_task

from apps.bookings.domain import expire_active_holds


@shared_task(ignore_result=True)
def expire_booking_holds_task() -> int:
    """Expire all eligible active BookingHolds via the bounded domain primitive.

    Returns:
        The number of holds that were expired.
    """
    return expire_active_holds(batch_size=100)
