from django.contrib import admin

from .models import BlockedTime, LocationClosure, ScheduleBreak, StaffSchedule


@admin.register(StaffSchedule)
class StaffScheduleAdmin(admin.ModelAdmin):
    list_display = (
        "staff_member",
        "location",
        "tenant",
        "weekday",
        "start_time",
        "end_time",
        "is_active",
    )
    list_filter = ("tenant", "location", "weekday", "is_active")
    raw_id_fields = ("tenant", "staff_member", "location")


@admin.register(ScheduleBreak)
class ScheduleBreakAdmin(admin.ModelAdmin):
    list_display = ("schedule", "label", "start_time", "end_time")
    raw_id_fields = ("schedule",)


@admin.register(BlockedTime)
class BlockedTimeAdmin(admin.ModelAdmin):
    list_display = ("tenant", "location", "staff_member", "start_at", "end_at", "created_by")
    list_filter = ("tenant", "location")
    raw_id_fields = ("tenant", "staff_member", "location", "created_by")


@admin.register(LocationClosure)
class LocationClosureAdmin(admin.ModelAdmin):
    list_display = ("tenant", "location", "start_at", "end_at")
    list_filter = ("tenant", "location")
    raw_id_fields = ("tenant", "location")
