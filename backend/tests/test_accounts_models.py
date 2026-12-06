"""Tests for User and TenantMembership model structure (no database required)."""
import django as _django

_django.setup()

from unittest import TestCase

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus, User


class UserModelTest(TestCase):
    def test_email_field_is_unique(self):
        email_field = User._meta.get_field("email")
        assert email_field.unique is True

    def test_has_required_fields(self):
        field_names = {f.name for f in User._meta.get_fields()}
        expected = {"id", "email", "phone", "first_name", "last_name",
                    "is_active", "is_staff", "is_superuser",
                    "password", "last_login", "created_at", "updated_at"}
        assert expected.issubset(field_names)

    def test_username_field_is_email(self):
        from django.contrib.auth import get_user_model
        UserModel = get_user_model()
        assert UserModel.USERNAME_FIELD == "email"

    def test_inherits_abstract_base_user_and_permissions_mixin(self):
        assert hasattr(User, "check_password")
        assert hasattr(User, "set_password")
        allowed_perms_methods = dir(User)
        assert "has_perm" in allowed_perms_methods

    def test_str_returns_email(self):
        u = User(email="admin@barberos.io")
        assert str(u) == "admin@barberos.io"


class TenantMembershipModelTest(TestCase):
    def test_has_required_fields(self):
        field_names = {f.name for f in TenantMembership._meta.get_fields()}
        expected = {"id", "tenant", "user", "role", "status",
                    "created_at", "updated_at"}
        assert expected.issubset(field_names)

    def test_unique_together_on_tenant_and_user(self):
        assert ("tenant", "user") in TenantMembership._meta.unique_together

    def test_has_role_index(self):
        index_fields = [idx.fields for idx in TenantMembership._meta.indexes]
        assert ["tenant", "role"] in index_fields

    def test_role_choices_contain_expected_values(self):
        codes = [c[0] for c in RoleChoices.choices]
        assert "OWNER" in codes
        assert "MANAGER" in codes
        assert "BARBER" in codes

    def test_membership_status_choices_contain_expected_values(self):
        codes = [c[0] for c in TenantMemberStatus.choices]
        assert "ACTIVE" in codes
        assert "INVITED" in codes
        assert "DISABLED" in codes

    def test_default_status_is_active(self):
        status_field = TenantMembership._meta.get_field("status")
        assert status_field.default == TenantMemberStatus.ACTIVE
