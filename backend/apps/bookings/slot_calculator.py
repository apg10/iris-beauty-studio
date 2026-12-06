"""Pure bookable-slot calculation for TASK-017."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils import timezone


@dataclass(frozen=True)
class BookableSlotData:
    """Customer-visible service interval and its optional scope identifiers."""

    start: datetime
    end: datetime
    staff_member_id: int | UUID | None = None
    location_id: int | UUID | None = None

    @property
    def duration_minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0


def _time_to_minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or touching half-open minute intervals."""
    ordered = sorted((start, end) for start, end in intervals if start < end)
    if not ordered:
        return []

    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def _subtract_intervals(
    available: Iterable[tuple[int, int]],
    blocked: Iterable[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Subtract half-open blocked intervals from half-open available ones."""
    result = list(available)
    for block_start, block_end in _merge_intervals(blocked):
        next_result: list[tuple[int, int]] = []
        for start, end in result:
            if block_end <= start or block_start >= end:
                next_result.append((start, end))
                continue
            if start < block_start:
                next_result.append((start, block_start))
            if block_end < end:
                next_result.append((block_end, end))
        result = next_result
    return result


def _object_id(value: object, field: str) -> object | None:
    direct = getattr(value, f"{field}_id", None)
    if direct is not None:
        return direct
    related = getattr(value, field, None)
    return getattr(related, "id", None)


def _iter_values(value: object | None) -> Iterable[object]:
    """Support plain iterables and Django related managers/querysets."""
    if value is None:
        return ()
    all_method = getattr(value, "all", None)
    if callable(all_method):
        return all_method()
    return value  # type: ignore[return-value]


def _matches_scope(
    value: object,
    *,
    tenant_id: object | None,
    location_id: object | None,
    staff_member_id: object | None,
) -> bool:
    """Apply known tenant/location/staff scope to an already supplied object."""
    object_tenant_id = _object_id(value, "tenant")
    if tenant_id is not None and object_tenant_id is not None and object_tenant_id != tenant_id:
        return False

    object_location_id = _object_id(value, "location")
    if location_id is not None and object_location_id is not None and object_location_id != location_id:
        return False

    object_staff_id = _object_id(value, "staff_member")
    return not (
        object_staff_id is not None
        and staff_member_id is not None
        and object_staff_id != staff_member_id
    )


def _coerce_timezone(value: str | tzinfo | None) -> tzinfo:
    if value is None:
        return timezone.get_current_timezone()
    if isinstance(value, str):
        return ZoneInfo(value)
    return value


def _local_day_start(target_date: date, local_timezone: tzinfo) -> datetime:
    return timezone.make_aware(datetime.combine(target_date, time.min), local_timezone)


def _round_trips_in_timezone(value: datetime, local_timezone: tzinfo) -> bool:
    round_tripped = value.astimezone(UTC).astimezone(local_timezone)
    return round_tripped.replace(fold=value.fold) == value


def _datetime_interval_for_day(
    start_at: datetime,
    end_at: datetime,
    target_date: date,
    local_timezone: tzinfo,
) -> tuple[int, int] | None:
    """Convert an aware/naive datetime interval to clipped local-day minutes."""
    if timezone.is_naive(start_at):
        start_at = timezone.make_aware(start_at, local_timezone)
    if timezone.is_naive(end_at):
        end_at = timezone.make_aware(end_at, local_timezone)

    day_start = _local_day_start(target_date, local_timezone)
    day_end = day_start + timedelta(days=1)
    start_at = start_at.astimezone(local_timezone)
    end_at = end_at.astimezone(local_timezone)
    clipped_start = max(start_at, day_start)
    clipped_end = min(end_at, day_end)
    if clipped_start >= clipped_end:
        return None

    start_minutes = int((clipped_start - day_start).total_seconds() // 60)
    end_seconds = int((clipped_end - day_start).total_seconds())
    end_minutes = (end_seconds + 59) // 60
    return start_minutes, end_minutes


def _blocked_intervals_for_day(
    objects: Iterable[object] | None,
    *,
    target_date: date,
    local_timezone: tzinfo,
    tenant_id: object | None,
    location_id: object | None,
    staff_member_id: object | None,
) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    for value in _iter_values(objects):
        if not _matches_scope(
            value,
            tenant_id=tenant_id,
            location_id=location_id,
            staff_member_id=staff_member_id,
        ):
            continue
        start_at = getattr(value, "start_at", None)
        end_at = getattr(value, "end_at", None)
        if start_at is None or end_at is None:
            continue
        interval = _datetime_interval_for_day(start_at, end_at, target_date, local_timezone)
        if interval is not None:
            intervals.append(interval)
    return intervals


def calculate_bookable_slots(
    *,
    service_duration_minutes: int,
    date: date,
    staff_schedule: object | None,
    location_closures_qs: Iterable[object] | None = None,
    blocked_times_qs: Iterable[object] | None = None,
    buffer_before: int = 0,
    buffer_after: int = 0,
    location_timezone: str | tzinfo | None = None,
) -> list[BookableSlotData]:
    """Return one-minute-granularity service intervals that fit the schedule.

    All intervals are half-open. Buffers constrain the occupied interval but are
    excluded from the customer-visible ``BookableSlotData`` service interval.
    ``location_timezone`` is the location IANA timezone used for local schedules
    and DST behavior. Querysets passed here must already be authorized by the
    caller; known tenant, location, and staff fields are rechecked when present.
    """
    if (
        staff_schedule is None
        or service_duration_minutes <= 0
        or buffer_before < 0
        or buffer_after < 0
    ):
        return []

    local_timezone = _coerce_timezone(location_timezone)

    weekday = getattr(staff_schedule, "weekday", None)
    if weekday != date.weekday():
        return []

    schedule_start = getattr(staff_schedule, "start_time", None)
    schedule_end = getattr(staff_schedule, "end_time", None)
    if schedule_start is None or schedule_end is None:
        return []
    schedule_start_min = _time_to_minutes(schedule_start)
    schedule_end_min = _time_to_minutes(schedule_end)
    if schedule_start_min >= schedule_end_min:
        return []

    tenant_id = _object_id(staff_schedule, "tenant")
    location_id = _object_id(staff_schedule, "location")
    staff_member_id = _object_id(staff_schedule, "staff_member")

    breaks = []
    for value in _iter_values(getattr(staff_schedule, "breaks", None)):
        start_time = getattr(value, "start_time", None)
        end_time = getattr(value, "end_time", None)
        if start_time is not None and end_time is not None:
            breaks.append((_time_to_minutes(start_time), _time_to_minutes(end_time)))

    available = _subtract_intervals(
        [(schedule_start_min, schedule_end_min)],
        breaks,
    )
    blocked = _blocked_intervals_for_day(
        blocked_times_qs,
        target_date=date,
        local_timezone=local_timezone,
        tenant_id=tenant_id,
        location_id=location_id,
        staff_member_id=staff_member_id,
    )
    closures = _blocked_intervals_for_day(
        location_closures_qs,
        target_date=date,
        local_timezone=local_timezone,
        tenant_id=tenant_id,
        location_id=location_id,
        staff_member_id=None,
    )
    available = _subtract_intervals(available, [*blocked, *closures])

    occupied_duration = service_duration_minutes + buffer_before + buffer_after
    slots: list[BookableSlotData] = []
    day_start = _local_day_start(date, local_timezone)
    for block_start, block_end in available:
        latest_occupied_start = block_end - occupied_duration
        for occupied_start in range(block_start, latest_occupied_start + 1):
            service_start = occupied_start + buffer_before
            service_end = service_start + service_duration_minutes
            slot_start = day_start + timedelta(minutes=service_start)
            slot_end = day_start + timedelta(minutes=service_end)
            if not (
                _round_trips_in_timezone(slot_start, local_timezone)
                and _round_trips_in_timezone(slot_end, local_timezone)
            ):
                continue
            slots.append(
                BookableSlotData(
                    start=slot_start,
                    end=slot_end,
                    staff_member_id=staff_member_id,
                    location_id=location_id,
                )
            )
    return slots
