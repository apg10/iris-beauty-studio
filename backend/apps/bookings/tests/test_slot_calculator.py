"""Focused pure-function tests for TASK-017."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.bookings.slot_calculator import BookableSlotData, calculate_bookable_slots

TARGET_DATE = date(2026, 8, 17)  # Monday


def aware_at(hour: int, minute: int = 0) -> datetime:
    return timezone.make_aware(datetime.combine(TARGET_DATE, time(hour, minute)))


def schedule(
    *,
    start: tuple[int, int] = (9, 0),
    end: tuple[int, int] = (17, 0),
    breaks: list[tuple[int, int, int, int]] | None = None,
    staff_id: int = 10,
    location_id: int = 20,
    tenant_id: int = 30,
) -> SimpleNamespace:
    return SimpleNamespace(
        weekday=TARGET_DATE.weekday(),
        start_time=time(*start),
        end_time=time(*end),
        tenant_id=tenant_id,
        staff_member_id=staff_id,
        location_id=location_id,
        breaks=[
            SimpleNamespace(start_time=time(sh, sm), end_time=time(eh, em))
            for sh, sm, eh, em in (breaks or [])
        ],
    )


def interval(
    start_hour: int,
    start_minute: int,
    end_hour: int,
    end_minute: int,
    *,
    staff_member_id: int | None = None,
    location_id: int = 20,
    tenant_id: int = 30,
) -> SimpleNamespace:
    return SimpleNamespace(
        start_at=aware_at(start_hour, start_minute),
        end_at=aware_at(end_hour, end_minute),
        staff_member_id=staff_member_id,
        location_id=location_id,
        tenant_id=tenant_id,
    )


def test_basic_slots_are_minute_granularity_and_timezone_aware():
    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(12, 0)),
    )

    assert slots[0].start == aware_at(9, 0)
    assert slots[0].end == aware_at(10, 0)
    assert slots[-1].start == aware_at(11, 0)
    assert slots[-1].end == aware_at(12, 0)
    assert all(slot.duration_minutes == 60 for slot in slots)


def test_breaks_remove_only_their_interval_and_overlapping_breaks_merge():
    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(
            start=(9, 0),
            end=(14, 0),
            breaks=[(10, 0, 11, 0), (10, 30, 11, 30)],
        ),
    )

    assert slots[0].start == aware_at(9, 0)
    assert slots[-1].end == aware_at(14, 0)
    assert all(not (slot.start < aware_at(11, 30) and slot.end > aware_at(10, 0)) for slot in slots)


def test_breaks_can_come_from_a_django_related_manager():
    staff_schedule = schedule(start=(9, 0), end=(12, 0), breaks=[(10, 0, 11, 0)])
    break_values = staff_schedule.breaks
    related_manager = SimpleNamespace(all=lambda: break_values)
    staff_schedule.breaks = related_manager

    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=staff_schedule,
    )

    assert slots[0].start == aware_at(9, 0)
    assert slots[-1].start == aware_at(11, 0)


def test_global_blocked_time_is_excluded():
    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(13, 0)),
        blocked_times_qs=[interval(10, 0, 11, 0)],
    )

    assert all(not (slot.start < aware_at(11, 0) and slot.end > aware_at(10, 0)) for slot in slots)


def test_staff_specific_block_only_applies_to_matching_staff():
    matching = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(11, 0), staff_id=10),
        blocked_times_qs=[interval(9, 0, 10, 0, staff_member_id=10)],
    )
    other_staff = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(11, 0), staff_id=11),
        blocked_times_qs=[interval(9, 0, 10, 0, staff_member_id=10)],
    )

    assert matching[0].start == aware_at(10, 0)
    assert other_staff[0].start == aware_at(9, 0)


def test_location_closure_only_applies_to_matching_location():
    matching = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(11, 0), location_id=20),
        location_closures_qs=[interval(9, 0, 10, 0, location_id=20)],
    )
    other_location = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(11, 0), location_id=21),
        location_closures_qs=[interval(9, 0, 10, 0, location_id=20)],
    )

    assert matching[0].start == aware_at(10, 0)
    assert other_location[0].start == aware_at(9, 0)


def test_buffers_constrain_occupancy_but_are_not_returned_in_service_interval():
    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(12, 0)),
        buffer_before=10,
        buffer_after=10,
    )

    assert slots[0].start == aware_at(9, 10)
    assert slots[0].end == aware_at(10, 10)
    assert slots[-1].end == aware_at(11, 50)


@pytest.mark.parametrize(
    ("duration", "before", "after"),
    [(0, 0, 0), (60, -1, 0), (60, 0, -1)],
)
def test_invalid_duration_or_buffers_return_no_slots(duration, before, after):
    assert calculate_bookable_slots(
        service_duration_minutes=duration,
        date=TARGET_DATE,
        staff_schedule=schedule(),
        buffer_before=before,
        buffer_after=after,
    ) == []


def test_schedule_on_another_weekday_returns_no_slots():
    other_day = schedule()
    other_day.weekday = (TARGET_DATE.weekday() + 1) % 7

    assert calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=other_day,
    ) == []


def test_utc_block_is_clipped_to_local_target_day():
    block = SimpleNamespace(
        start_at=datetime(
            TARGET_DATE.year,
            TARGET_DATE.month,
            TARGET_DATE.day,
            11,
            30,
            tzinfo=dt_timezone(timedelta(hours=2)),
        ),
        end_at=datetime(
            TARGET_DATE.year,
            TARGET_DATE.month,
            TARGET_DATE.day,
            12,
            30,
            tzinfo=dt_timezone(timedelta(hours=2)),
        ),
        staff_member_id=None,
        location_id=20,
        tenant_id=30,
    )
    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=TARGET_DATE,
        staff_schedule=schedule(start=(9, 0), end=(12, 0)),
        blocked_times_qs=[block],
    )

    assert all(slot.start >= aware_at(10, 30) for slot in slots)


def test_location_timezone_is_explicit_for_slot_generation():
    local_date = date(2026, 8, 16)  # Sunday in New York, Monday in UTC for late slots.
    ny_timezone = ZoneInfo("America/New_York")
    staff_schedule = schedule(start=(19, 0), end=(22, 0))
    staff_schedule.weekday = local_date.weekday()

    slots = calculate_bookable_slots(
        service_duration_minutes=60,
        date=local_date,
        staff_schedule=staff_schedule,
        location_timezone=ny_timezone,
    )

    assert slots[0].start == datetime(2026, 8, 16, 19, 0, tzinfo=ny_timezone)
    assert slots[0].start.astimezone(UTC).date() == date(2026, 8, 16)


def test_spring_forward_omits_nonexistent_local_slots():
    local_date = date(2026, 3, 8)
    ny_timezone = ZoneInfo("America/New_York")
    staff_schedule = schedule(start=(1, 0), end=(4, 0))
    staff_schedule.weekday = local_date.weekday()

    slots = calculate_bookable_slots(
        service_duration_minutes=30,
        date=local_date,
        staff_schedule=staff_schedule,
        location_timezone=ny_timezone,
    )

    assert slots
    assert all(slot.start.hour != 2 and slot.end.hour != 2 for slot in slots)
    assert all(
        slot.start.astimezone(UTC).astimezone(ny_timezone).replace(
            fold=slot.start.fold
        )
        == slot.start
        for slot in slots
    )


def test_fall_back_slots_are_timezone_aware_and_unambiguous_instants():
    local_date = date(2026, 11, 1)
    ny_timezone = ZoneInfo("America/New_York")
    staff_schedule = schedule(start=(1, 0), end=(3, 0))
    staff_schedule.weekday = local_date.weekday()

    slots = calculate_bookable_slots(
        service_duration_minutes=30,
        date=local_date,
        staff_schedule=staff_schedule,
        location_timezone=ny_timezone,
    )

    assert slots
    assert all(slot.start.tzinfo is ny_timezone for slot in slots)
    assert len({slot.start.astimezone(UTC) for slot in slots}) == len(slots)


def test_bookable_slot_data_is_frozen():
    slot = BookableSlotData(start=aware_at(9, 0), end=aware_at(10, 0))

    with pytest.raises(FrozenInstanceError):
        slot.start = aware_at(8, 0)
