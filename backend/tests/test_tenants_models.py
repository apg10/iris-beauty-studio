"""Tests for Tenant and Location model structure (no database required)."""
import django as _django

_django.setup()

from unittest import TestCase

from apps.tenants.models import Location, Tenant, TenantStatus


class TenantModelTest(TestCase):
    def test_has_required_fields(self):
        field_names = {f.name for f in Tenant._meta.get_fields()}
        expected = {"id", "name", "slug", "legal_name", "contact_email",
                    "contact_phone", "timezone", "currency", "status",
                    "created_at", "updated_at"}
        assert expected.issubset(field_names)

    def test_slug_is_unique(self):
        slug_field = Tenant._meta.get_field("slug")
        assert slug_field.unique is True

    def test_status_choices_contain_expected_values(self):
        codes = [c[0] for c in TenantStatus.choices]
        assert "ACTIVE" in codes
        assert "SUSPENDED" in codes
        assert "ARCHIVED" in codes

    def test_default_is_active_status(self):
        status_field = Tenant._meta.get_field("status")
        assert status_field.default == TenantStatus.ACTIVE

    def test_default_timezone_is_utc(self):
        tz_field = Tenant._meta.get_field("timezone")
        assert tz_field.default == "UTC"

    def test_default_currency_is_usd(self):
        cur_field = Tenant._meta.get_field("currency")
        assert cur_field.default == "USD"

    def test_string_representation(self):
        t = Tenant(name="Test Shop", slug="test-shop", legal_name="T")
        assert str(t) == "Test Shop"


class LocationModelTest(TestCase):
    def test_has_required_fields(self):
        field_names = {f.name for f in Location._meta.get_fields()}
        expected = {"id", "tenant", "name", "address", "phone",
                    "timezone", "is_active", "created_at", "updated_at"}
        assert expected.issubset(field_names)

    def test_tenant_fk_points_to_tenant_model(self):
        fk_field = Location._meta.get_field("tenant")
        assert fk_field.related_model is Tenant
        # on_delete should be the Django CASCADE constant
        assert fk_field.remote_field.on_delete.__name__ == "CASCADE"

    def test_has_active_index_on_tenant_fk(self):
        index_fields = [idx.fields for idx in Location._meta.indexes]
        assert ["tenant", "is_active"] in index_fields

    def test_default_is_active_true(self):
        ia_field = Location._meta.get_field("is_active")
        assert ia_field.default is True

    def test_string_representation(self):
        from apps.tenants.models import Tenant as TModel
        t = TModel(name="ShopA", slug="shopa", legal_name="T")
        loc = Location(name="Branch1", tenant=t)  # type: ignore[arg-type]
        assert str(loc) == "ShopA — Branch1"
