"""Tests for the tenant-scoped service catalog API."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.bookings.models import BookingPolicy
from apps.services.models import Service, ServiceCategory, ServiceStaff
from apps.staff.models import StaffMember
from apps.tenants.models import Tenant


class ServiceCatalogAPITestCase(APITestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(
            name="Main Shop",
            slug="main-shop",
            legal_name="Main Shop Pty Ltd",
        )
        self.other_tenant = Tenant.objects.create(
            name="Other Shop",
            slug="other-shop",
            legal_name="Other Shop Pty Ltd",
        )

        self.owner = self._user("owner@example.com")
        self.manager = self._user("manager@example.com")
        self.barber = self._user("barber@example.com")
        self.invited = self._user("invited@example.com")
        self.disabled = self._user("disabled@example.com")

        self._membership(self.owner, RoleChoices.OWNER)
        self._membership(self.manager, RoleChoices.MANAGER)
        self._membership(self.barber, RoleChoices.BARBER)
        self._membership(
            self.invited,
            RoleChoices.MANAGER,
            status_value=TenantMemberStatus.INVITED,
        )
        self._membership(
            self.disabled,
            RoleChoices.MANAGER,
            status_value=TenantMemberStatus.DISABLED,
        )

        self.category = ServiceCategory.objects.create(
            tenant=self.tenant,
            name="Haircuts",
            description="Core haircut services.",
        )
        self.booking_policy = BookingPolicy.objects.create(
            tenant=self.tenant,
            name="Main Policy",
            is_default=True,
        )
        self.other_category = ServiceCategory.objects.create(
            tenant=self.other_tenant,
            name="Other Haircuts",
        )
        self.other_booking_policy = BookingPolicy.objects.create(
            tenant=self.other_tenant,
            name="Other Policy",
            is_default=True,
        )
        self.staff_member = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Alex Barber",
            is_bookable=True,
        )
        self.other_staff_member = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
            is_bookable=True,
        )

    def _user(self, email):
        return get_user_model().objects.create_user(email=email, password="password123")

    def _membership(self, user, role, status_value=TenantMemberStatus.ACTIVE):
        return TenantMembership.objects.create(
            tenant=self.tenant,
            user=user,
            role=role,
            status=status_value,
        )

    def _authenticate(self, user, tenant=None):
        self.client.force_login(user)
        self.client.credentials(HTTP_X_TENANT_ID=str((tenant or self.tenant).pk))

    def _service_payload(self, **overrides):
        payload = {
            "name": "Classic Fade",
            "description": "A clean classic fade.",
            "category": self.category.pk,
            "booking_policy": self.booking_policy.pk,
            "price": "35.00",
            "duration_minutes": 45,
            "currency": "USD",
        }
        payload.update(overrides)
        return payload

    def test_anonymous_request_is_denied(self):
        response = self.client.get("/api/services/categories/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_tenant_context_is_denied(self):
        user_without_membership = self._user("nomembership@example.com")
        self.client.force_login(user_without_membership)

        response = self.client.get("/api/services/categories/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_inactive_memberships_are_denied(self):
        for user in (self.invited, self.disabled):
            self.client.logout()
            self._authenticate(user)

            response = self.client.get("/api/services/categories/")

            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_can_create_category_and_payload_tenant_is_ignored(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/services/categories/",
            {
                "name": "Beards",
                "description": "Beard services.",
                "tenant": self.other_tenant.pk,
            },
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        category = ServiceCategory.objects.get(pk=response.data["id"])
        self.assertEqual(category.tenant, self.tenant)

    def test_manager_can_update_category(self):
        self._authenticate(self.manager)

        response = self.client.patch(
            f"/api/services/categories/{self.category.pk}/",
            {"name": "Updated Haircuts"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.category.refresh_from_db()
        self.assertEqual(self.category.name, "Updated Haircuts")

    def test_barber_can_read_but_not_write(self):
        self._authenticate(self.barber)

        read_response = self.client.get("/api/services/categories/")
        write_response = self.client.post(
            "/api/services/categories/",
            {"name": "Unauthorized"},
        )

        self.assertEqual(read_response.status_code, status.HTTP_200_OK)
        self.assertEqual(write_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_category_list_and_detail_are_isolated(self):
        self._authenticate(self.owner)

        list_response = self.client.get("/api/services/categories/")
        detail_response = self.client.get(
            f"/api/services/categories/{self.other_category.pk}/"
        )

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        ids = {item["id"] for item in list_response.data}
        self.assertIn(self.category.pk, ids)
        self.assertNotIn(self.other_category.pk, ids)
        self.assertEqual(detail_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_owner_can_create_service_with_same_tenant_staff(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/services/services/",
            self._service_payload(assigned_staff_ids=[self.staff_member.pk]),
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        service = Service.objects.get(pk=response.data["id"])
        self.assertEqual(service.tenant, self.tenant)
        self.assertEqual(service.booking_policy, self.booking_policy)
        self.assertEqual(service.price, Decimal("35.00"))
        self.assertTrue(
            ServiceStaff.objects.filter(
                service=service,
                staff_member=self.staff_member,
                is_active=True,
            ).exists()
        )

    def test_payload_tenant_cannot_change_service_ownership(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/services/services/",
            self._service_payload(tenant=self.other_tenant.pk),
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        service = Service.objects.get(pk=response.data["id"])
        self.assertEqual(service.tenant, self.tenant)

    def test_cross_tenant_category_on_service_create_is_rejected(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/services/services/",
            self._service_payload(category=self.other_category.pk),
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Service.objects.filter(name="Classic Fade").exists())

    def test_cross_tenant_booking_policy_on_service_create_is_rejected(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/services/services/",
            self._service_payload(booking_policy=self.other_booking_policy.pk),
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Service.objects.filter(name="Classic Fade").exists())

    def test_cross_tenant_staff_assignment_is_rejected(self):
        self._authenticate(self.owner)

        response = self.client.post(
            "/api/services/services/",
            self._service_payload(assigned_staff_ids=[self.other_staff_member.pk]),
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Service.objects.filter(name="Classic Fade").exists())

    def test_service_list_detail_and_filters_are_tenant_scoped(self):
        service = Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="Own Service",
            price=Decimal("25.00"),
            duration_minutes=30,
        )
        other_service = Service.objects.create(
            tenant=self.other_tenant,
            category=self.other_category,
            name="Other Service",
            price=Decimal("25.00"),
            duration_minutes=30,
        )
        ServiceStaff.objects.create(service=service, staff_member=self.staff_member)

        self._authenticate(self.owner)
        list_response = self.client.get("/api/services/services/")
        staff_filter_response = self.client.get(
            f"/api/services/services/?staff_id={self.staff_member.pk}"
        )
        other_detail_response = self.client.get(
            f"/api/services/services/{other_service.pk}/"
        )

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        ids = {item["id"] for item in list_response.data}
        self.assertIn(service.pk, ids)
        self.assertNotIn(other_service.pk, ids)
        self.assertEqual(
            [item["id"] for item in staff_filter_response.data], [service.pk]
        )
        self.assertEqual(other_detail_response.status_code, status.HTTP_404_NOT_FOUND)

    def test_service_update_can_resync_staff_assignments(self):
        service = Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="Shape Up",
            price=Decimal("20.00"),
            duration_minutes=20,
        )

        self._authenticate(self.owner)
        response = self.client.patch(
            f"/api/services/services/{service.pk}/",
            {"assigned_staff_ids": [self.staff_member.pk], "price": "22.50"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        service.refresh_from_db()
        self.assertEqual(service.price, Decimal("22.50"))
        self.assertTrue(
            service.assigned_staff.filter(
                staff_member=self.staff_member,
                is_active=True,
            ).exists()
        )

    def test_service_delete_soft_deactivates(self):
        service = Service.objects.create(
            tenant=self.tenant,
            category=self.category,
            name="To Deactivate",
            price=Decimal("20.00"),
            duration_minutes=20,
        )

        self._authenticate(self.owner)
        response = self.client.delete(f"/api/services/services/{service.pk}/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        service.refresh_from_db()
        self.assertFalse(service.is_active)

    def test_category_delete_soft_deactivates(self):
        self._authenticate(self.owner)

        response = self.client.delete(f"/api/services/categories/{self.category.pk}/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.category.refresh_from_db()
        self.assertFalse(self.category.is_active)
