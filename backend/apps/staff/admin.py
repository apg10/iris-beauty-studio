"""Admin registration for staff models — TASK-010."""

from django.contrib import admin

from .models import StaffLocation, StaffMember


@admin.register(StaffMember)
class StaffMemberAdmin(admin.ModelAdmin):
    list_display = ("display_name", "tenant", "is_active", "is_bookable")
    list_filter = ("is_active", "is_bookable", "role_label")
    search_fields = ("display_name", "bio")
    raw_id_fields = ("tenant", "user")


@admin.register(StaffLocation)
class StaffLocationAdmin(admin.ModelAdmin):
    list_display = (
        "staff_member",
        "location",
        "is_primary",
        "created_at",
    )
    list_filter = ("is_primary",)
    raw_id_fields = ("staff_member", "location")
