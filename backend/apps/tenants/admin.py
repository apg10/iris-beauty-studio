from django.contrib import admin

from .models import Location, Tenant


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "status", "timezone", "currency"]
    list_filter = ["status", "timezone", "currency"]
    search_fields = ["name", "slug", "legal_name", "contact_email"]
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ["name", "tenant", "timezone", "is_active"]
    list_filter = ["is_active", "timezone"]
    search_fields = ["name", "address", "phone"]
