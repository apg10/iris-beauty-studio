"""Admin registration for service catalog models — TASK-011."""

from django.contrib import admin

from .models import Service, ServiceCategory, ServiceStaff


@admin.register(ServiceCategory)
class ServiceCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "tenant", "is_active", "sort_order")
    list_filter = ("is_active", "tenant")
    search_fields = ("name", "description")
    raw_id_fields = ("tenant",)


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "category",
        "booking_policy",
        "price",
        "duration_minutes",
        "tenant",
        "is_active",
    )
    list_filter = ("is_active", "tenant", "category", "booking_policy")
    search_fields = ("name", "description")
    raw_id_fields = ("tenant", "category", "booking_policy")


@admin.register(ServiceStaff)
class ServiceStaffAdmin(admin.ModelAdmin):
    list_display = ("service", "staff_member", "is_active")
    list_filter = ("is_active",)
    raw_id_fields = ("service", "staff_member")
