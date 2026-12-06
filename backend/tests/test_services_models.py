"""Tests for Service catalog models - TASK-011."""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib import admin as django_admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from apps.bookings.models import BookingPolicy
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.tenants.models import Tenant


@pytest.fixture()
def tenant_a(db):
    return Tenant.objects.create(name="Shop A", slug="shop-a", legal_name="Shop A LLC")


@pytest.fixture()
def tenant_b(db):
    return Tenant.objects.create(name="Shop B", slug="shop-b", legal_name="Shop B LLC")


@pytest.fixture()
def category(tenant_a):
    return ServiceCategory.objects.create(name="Perm", tenant=tenant_a)


@pytest.fixture()
def booking_policy(tenant_a):
    return BookingPolicy.objects.create(
        tenant=tenant_a,
        name="Default Policy",
        is_default=True,
    )


@pytest.fixture()
def service(tenant_a, category):
    return Service.objects.create(
        name="Classic Perm", description="Full head perm", category=category,
        price=Decimal("49.99"), duration_minutes=90, currency="USD",
        buffer_before_minutes=15, buffer_after_minutes=10, tenant=tenant_a,
    )


@pytest.fixture()
def staff_member(tenant_a):
    UserModel = get_user_model()
    user = UserModel(email="bob@test.com")
    user.username = "bob"  # type: ignore[attr-defined]
    user.set_password("Pass1234!")  # type: ignore[attr-defined]
    user.save(force_insert=True)
    from apps.staff.models import StaffMember
    return StaffMember.objects.create(user=user, display_name="Bob Barber", tenant=tenant_a)


def _make_staff(tenant):
    UserModel = get_user_model()
    user = UserModel(email=f"staff+{str(tenant.pk)[-4:] if tenant.pk else '0'}@test.com")
    user.username = f"staff_{tenant.slug}"  # type: ignore[attr-defined]
    user.set_password("Pass1234!")  # type: ignore[attr-defined]
    user.save(force_insert=True)
    from apps.staff.models import StaffMember
    return StaffMember.objects.create(user=user, display_name=f"Staff {tenant.name}", tenant=tenant)


class TestServiceCategoryModel:
    def test_create_and_str(self, category):
        assert category.pk is not None
        assert "Perm" in str(category)

    @pytest.mark.django_db
    def test_unique_category_name_per_tenant(self, tenant_a):
        ServiceCategory.objects.create(name="Perm", tenant=tenant_a)
        with pytest.raises(IntegrityError):
            ServiceCategory.objects.create(name="Perm", tenant=tenant_a)


class TestServiceModel:
    def test_create_and_str(self, service, tenant_a):
        assert service.pk is not None
        assert "Classic Perm" in str(service)

    @pytest.mark.parametrize("invalid_price", [0, Decimal(-1), -5])
    def test_price_must_be_positive(self, tenant_a, invalid_price):
        svc = Service(tenant=tenant_a, name="Free Perm")
        svc.price = invalid_price
        with pytest.raises(ValidationError, match="price must be greater"):
            svc.full_clean()

    @pytest.mark.parametrize("invalid_duration", [0, -1])
    def test_duration_must_be_positive(self, tenant_a, invalid_duration):
        svc = Service(
            tenant=tenant_a, name="Test Perm", price=Decimal("10.00"),
            duration_minutes=invalid_duration,
        )
        with pytest.raises(ValidationError, match="Duration must"):
            svc.full_clean()

    @pytest.mark.parametrize("neg_buffer", [-1])
    def test_buffers_must_be_non_negative(self, tenant_a, neg_buffer):
        svc = Service(
            tenant=tenant_a, name="Test Perm", price=Decimal("10.00"),
            duration_minutes=30, buffer_before_minutes=neg_buffer,
        )
        with pytest.raises(ValidationError, match="Buffer cannot"):
            svc.full_clean()

    @pytest.mark.django_db
    def test_category_cross_tenant_fails_clean(self):
        shop_a = Tenant.objects.create(name="Shop A", slug="shop-xa", legal_name="Shop A LLC")
        shop_b = Tenant.objects.create(name="Shop B", slug="shop-xb", legal_name="Shop B LLC")
        cat_b = ServiceCategory(name="Perm", tenant=shop_b)
        cat_b.full_clean()
        cat_b.save(force_insert=True)
        svc = Service(name="Cross Perm", price=Decimal("10.00"), duration_minutes=30, category=cat_b)
        with patch.object(svc, 'tenant_id', shop_a.pk), pytest.raises(ValidationError, match="category must belong"):
            svc.full_clean()

    @pytest.mark.django_db
    def test_multiple_services_same_category(self, category, tenant_a):
        svc1 = Service.objects.create(name="Perm A", category=category, tenant=tenant_a, price=Decimal("10.00"), duration_minutes=30)
        svc2 = Service.objects.create(name="Perm B", category=category, tenant=tenant_a, price=Decimal("20.00"), duration_minutes=45)
        assert svc1.pk != svc2.pk
        assert category.services.count() == 2

    @pytest.mark.django_db
    def test_default_currency_is_usd(self, tenant_a):
        svc = Service.objects.create(name="Cut", tenant=tenant_a, price=Decimal("5.00"), duration_minutes=30)
        assert svc.currency == "USD"

    @pytest.mark.django_db
    def test_booking_policy_can_be_linked(self, tenant_a, category, booking_policy):
        svc = Service.objects.create(
            name="Policy Cut",
            tenant=tenant_a,
            category=category,
            booking_policy=booking_policy,
            price=Decimal("25.00"),
            duration_minutes=30,
        )

        assert svc.booking_policy == booking_policy

    @pytest.mark.django_db
    def test_booking_policy_is_optional(self, tenant_a, category):
        svc = Service.objects.create(
            name="No Policy Cut",
            tenant=tenant_a,
            category=category,
            price=Decimal("25.00"),
            duration_minutes=30,
        )

        assert svc.booking_policy is None

    @pytest.mark.django_db
    def test_booking_policy_cross_tenant_fails_clean(self):
        shop_a = Tenant.objects.create(name="Shop A", slug="policy-shop-a", legal_name="Shop A LLC")
        shop_b = Tenant.objects.create(name="Shop B", slug="policy-shop-b", legal_name="Shop B LLC")
        policy_b = BookingPolicy.objects.create(name="Other Policy", tenant=shop_b)
        svc = Service(
            name="Cross Policy Service",
            tenant=shop_a,
            booking_policy=policy_b,
            price=Decimal("25.00"),
            duration_minutes=30,
        )

        with pytest.raises(ValidationError, match="Booking policy must belong"):
            svc.full_clean()

    @pytest.mark.django_db
    def test_buffer_defaults_zero(self, tenant_a, category):
        svc = Service.objects.create(name="Cut", tenant=tenant_a, category=category, price=Decimal("5.00"), duration_minutes=30)
        assert svc.buffer_before_minutes == 0
        assert svc.buffer_after_minutes == 0

    @pytest.mark.django_db
    def test_price_is_decimal(self, service):
        assert isinstance(service.price, Decimal)


class TestServiceStaffModel:
    def test_create_link(self, service, staff_member):
        link = ServiceStaff.objects.create(service=service, staff_member=staff_member)
        assert link.pk is not None
        assert "→" in str(link)

    @pytest.mark.django_db
    def test_cross_tenant_staff_fails_clean(self):
        shop_a = Tenant.objects.create(name="Shop A", slug="shop-ya", legal_name="Shop A LLC")
        shop_b = Tenant.objects.create(name="Shop B", slug="shop-yb", legal_name="Shop B LLC")
        svc = Service.objects.create(name="Perm", tenant=shop_a, price=Decimal("10.00"), duration_minutes=30)
        sm_b = _make_staff(shop_b)
        link = ServiceStaff(service=svc, staff_member=sm_b)
        with pytest.raises(ValidationError, match="tenant"):
            link.full_clean()

    def test_duplicate_link_fails(self, service, staff_member):
        ServiceStaff.objects.create(service=service, staff_member=staff_member)
        with pytest.raises(IntegrityError):
            ServiceStaff.objects.create(service=service, staff_member=staff_member)


class TestAdminRegistration:
    @pytest.mark.django_db
    def test_service_category_registered(self):
        assert django_admin.site.is_registered(ServiceCategory)

    @pytest.mark.django_db
    def test_service_registered(self):
        assert django_admin.site.is_registered(Service)

    @pytest.mark.django_db
    def test_service_staff_registered(self):
        assert django_admin.site.is_registered(ServiceStaff)
