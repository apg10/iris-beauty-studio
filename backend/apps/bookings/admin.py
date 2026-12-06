from django.contrib import admin

from .models import BookingPolicy


@admin.register(BookingPolicy)
class BookingPolicyAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "tenant",
        "deposit_type",
        "deposit_value",
        "is_default",
        "created_at",
    )
    list_filter = (
        "deposit_type",
        "late_cancel_action",
        "no_show_action",
        "is_default",
    )
    search_fields = ("name", "tenant__name")
    raw_id_fields = ("tenant",)
