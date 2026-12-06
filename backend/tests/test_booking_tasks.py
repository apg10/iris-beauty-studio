"""Tests for periodic hold-expiry Celery task."""

from datetime import timedelta
from unittest.mock import patch

from django.conf import settings as django_settings
from django.test import TestCase


class ExpireBookingHoldsTaskTest(TestCase):
    """Verify the Celery task delegates correctly and returns counts."""

    def test_task_delegates_to_expire_active_holds(self):
        from apps.bookings.tasks import expire_booking_holds_task

        # Patch the domain function to prove delegation.
        with patch(
            "apps.bookings.tasks.expire_active_holds",
            return_value=7,
        ) as mock_expire:
            # Call .run() to execute synchronously in-process (bypasses Celery broker).
            result = expire_booking_holds_task.run()
            self.assertEqual(result, 7)
            mock_expire.assert_called_once_with(batch_size=100)


class BeatScheduleTest(TestCase):
    """Verify the Beat schedule entry is exactly as required."""

    def test_schedule_entry_exists_with_correct_fields(self):
        schedule = getattr(django_settings, "CELERY_BEAT_SCHEDULE", {})
        self.assertIsNotNone(
            schedule,
            "CELERY_BEAT_SCHEDULE must be defined in Django settings.",
        )
        entry = schedule.get("expire-active-booking-holds-every-minute")
        self.assertIsNotNone(entry, "Beat schedule must contain the stable key.")

        self.assertEqual(
            entry["task"],
            "apps.bookings.tasks.expire_booking_holds_task",
        )
        self.assertEqual(entry["schedule"], timedelta(minutes=1))
        self.assertEqual(entry["kwargs"], {"batch_size": 100})
