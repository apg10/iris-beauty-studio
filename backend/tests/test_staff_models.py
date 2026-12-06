"""Tests for StaffMember and StaffLocation - TASK-010."""
from __future__ import annotations

import pytest
from django.db import IntegrityError

from apps.staff.models import StaffLocation, StaffMember
from apps.tenants.models import Location, Tenant


@pytest.fixture()
def tenant(db):
    return Tenant.objects.create(name="Test Shop", slug="test-shop")


@pytest.fixture()
def location(db, tenant):
    return Location.objects.create(tenant=tenant, name="Main Shop")


@pytest.fixture()
def staff_member(db, tenant):
    return StaffMember.objects.create(
        tenant=tenant,
        display_name="Carlos Barber",
        bio="10 years experience",
        role_label="senior-barber",
        is_bookable=True,
    )


@pytest.fixture()
def user(db):
    """Create a raw User instance — BarberOS User has no 'username' field (email-only)."""
    from django.contrib.auth import get_user_model

    UserModel = get_user_model()
    return UserModel.objects.create_user(
        email="user@example.com", password="Pass1234!"
    )


# ---------------------------------------------------------------------------
# StaffMember tests
# ---------------------------------------------------------------------------


class TestStaffMemberCreate:
    def test_create_and_save_with_required_fields(self, tenant):
        member = StaffMember(
            tenant=tenant,
            display_name="Ana Rosa",
            is_bookable=True,
        )
        member.full_clean()
        member.save()
        assert member.pk is not None
        assert member.tenant == tenant
        assert member.display_name == "Ana Rosa"
        assert member.is_active is True
        assert member.bio == ""
        assert member.avatar_url == ""
        assert member.role_label == ""

    def test_create_all_fields(self, tenant):
        member = StaffMember.objects.create(
            tenant=tenant,
            display_name="Luis Vega",
            bio="Specialist in fades",
            avatar_url="https://example.com/avatar.jpg",
            role_label="stylist",
            is_bookable=False,
        )
        assert member.pk is not None

    def test_tenant_cascade_deletes_staff(self, staff_member):
        """StaffMember deletes on tenant deletion (CASCADE FK)."""
        mid = staff_member.pk
        staff_member.tenant.delete()
        assert not StaffMember.objects.filter(pk=mid).exists()


class TestStaffMemberUniqueConstraint:
    def test_first_tenant_user_pair_succeeds(self, tenant, user):
        m1 = StaffMember.objects.create(
            tenant=tenant, display_name="Profile A", user=user
        )
        assert m1.pk is not None

    def test_duplicate_tenant_user_raises(self, tenant, user):
        """Two rows with same tenant+user should fail on second."""
        StaffMember.objects.create(
            tenant=tenant, display_name="Profile A", user=user
        )
        member2 = StaffMember(tenant=tenant, display_name="Profile B", user=user)
        with pytest.raises(IntegrityError):
            member2.save()


class TestStaffMemberStr:
    def test_str_with_display_name(self, tenant):
        m = StaffMember(tenant=tenant, display_name="Pablo R.")
        assert str(m) == "Pablo R. (Test Shop)"


# ---------------------------------------------------------------------------
# StaffLocation tests
# ---------------------------------------------------------------------------


class TestStaffLocationCreate:
    def test_create_basic_link(self, staff_member, location):
        link = StaffLocation.objects.create(
            staff_member=staff_member,
            location=location,
            is_primary=True,
        )
        assert link.pk is not None
        assert link.is_primary is True

    def test_str_includes_staff_and_location(self, staff_member, location):
        link = StaffLocation.objects.create(
            staff_member=staff_member,
            location=location,
            is_primary=False,
        )
        assert str(link) == "Carlos Barber (Test Shop) @ Main Shop"

    def test_unique_staff_location_constraint(self, staff_member, location):
        """Second identical (staff, location) pair should fail."""
        StaffLocation.objects.create(
            staff_member=staff_member,
            location=location,
            is_primary=False,
        )
        link2 = StaffLocation(staff_member=staff_member, location=location)
        with pytest.raises(IntegrityError):
            link2.save()

    def test_unique_primary_constraint(self, staff_member, location):
        """Two primary locations for same staff should fail on second."""
        StaffLocation.objects.create(
            staff_member=staff_member,
            location=location,
            is_primary=True,
        )
        from apps.tenants.models import Location as LocModel

        other_loc = LocModel.objects.create(
            tenant=staff_member.tenant, name="Second Shop"
        )
        link2 = StaffLocation(staff_member=staff_member, location=other_loc, is_primary=True)
        with pytest.raises(IntegrityError):
            link2.save()
