"""HTTP tests for the tenant-scoped BlockedTime API."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.accounts.models import RoleChoices, TenantMembership, TenantMemberStatus
from apps.availability.models import BlockedTime
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


class BlockedTimeAPITestCase(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Main Shop", slug="blocked-main")
        self.other_tenant = Tenant.objects.create(name="Other Shop", slug="blocked-other")
        self.location = Location.objects.create(tenant=self.tenant, name="Main Location")
        self.other_location = Location.objects.create(
            tenant=self.other_tenant,
            name="Other Location",
        )
        self.staff_member = StaffMember.objects.create(
            tenant=self.tenant,
            display_name="Main Barber",
        )
        self.other_staff_member = StaffMember.objects.create(
            tenant=self.other_tenant,
            display_name="Other Barber",
        )
        self.owner = self.create_user("blocked-owner@example.com", RoleChoices.OWNER)
        self.manager = self.create_user("blocked-manager@example.com", RoleChoices.MANAGER)
        self.barber = self.create_user("blocked-barber@example.com", RoleChoices.BARBER)
        self.invited = self.create_user(
            "blocked-invited@example.com",
            RoleChoices.MANAGER,
            TenantMemberStatus.INVITED,
        )
        self.disabled = self.create_user(
            "blocked-disabled@example.com",
            RoleChoices.MANAGER,
            TenantMemberStatus.DISABLED,
        )
        self.start = timezone.now().replace(microsecond=0)
        self.end = self.start + timedelta(hours=2)

    def create_user(self, email, role, membership_status=TenantMemberStatus.ACTIVE):
        user = get_user_model().objects.create_user(email=email, password="password123")
        TenantMembership.objects.create(
            tenant=self.tenant,
            user=user,
            role=role,
            status=membership_status,
        )
        return user

    def authenticate(self, user, tenant=None):
        client = APIClient()
        client.force_login(user)
        client.credentials(HTTP_X_TENANT_ID=str((tenant or self.tenant).pk))
        return client

    def payload(self, **overrides):
        data = {
            "staff_member_id": self.staff_member.pk,
            "location_id": self.location.pk,
            "start_at": self.start.isoformat(),
            "end_at": self.end.isoformat(),
            "reason": "Maintenance",
        }
        data.update(overrides)
        return data

    def create_blocked_time(self, **overrides):
        return BlockedTime.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            start_at=overrides.get("start_at", self.start),
            end_at=overrides.get("end_at", self.end),
            reason=overrides.get("reason", "Maintenance"),
            created_by=overrides.get("created_by", self.owner),
        )

    def test_anonymous_and_inactive_members_are_denied(self):
        self.assertEqual(
            APIClient().get("/api/blocked-times/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        for user in (self.invited, self.disabled):
            self.assertEqual(
                self.authenticate(user).get("/api/blocked-times/").status_code,
                status.HTTP_403_FORBIDDEN,
            )

    def test_barber_can_read_but_not_write(self):
        blocked = self.create_blocked_time()
        client = self.authenticate(self.barber)

        self.assertEqual(client.get("/api/blocked-times/").status_code, status.HTTP_200_OK)
        self.assertEqual(
            client.post("/api/blocked-times/", self.payload()).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            client.delete(f"/api/blocked-times/{blocked.pk}/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_owner_crud_assigns_tenant_and_creator_server_side(self):
        client = self.authenticate(self.owner)
        response = client.post(
            "/api/blocked-times/",
            self.payload(tenant_id=self.other_tenant.pk, created_by_id=self.manager.pk),
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        blocked = BlockedTime.objects.get(pk=response.data["id"])
        self.assertEqual(blocked.tenant, self.tenant)
        self.assertEqual(blocked.created_by, self.owner)

        response = client.patch(
            f"/api/blocked-times/{blocked.pk}/",
            {"reason": "Updated"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["reason"], "Updated")

        response = client.delete(f"/api/blocked-times/{blocked.pk}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(BlockedTime.objects.filter(pk=blocked.pk).exists())

    def test_blocked_time_writes_use_availability_lock_protocol(self):
        client = self.authenticate(self.owner)

        with patch("apps.availability.views._lock_availability_scope") as lock_scope:
            response = client.post("/api/blocked-times/", self.payload())
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertTrue(lock_scope.called)
        blocked = BlockedTime.objects.get(pk=response.data["id"])

        with patch("apps.availability.views._lock_availability_scope") as lock_scope:
            response = client.patch(
                f"/api/blocked-times/{blocked.pk}/",
                {"reason": "Protocol update"},
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertGreaterEqual(lock_scope.call_count, 2)

        with patch("apps.availability.views._lock_availability_scope") as lock_scope:
            response = client.delete(f"/api/blocked-times/{blocked.pk}/")
            self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
            self.assertTrue(lock_scope.called)

    def test_manager_can_create(self):
        response = self.authenticate(self.manager).post(
            "/api/blocked-times/",
            self.payload(),
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    def test_cross_tenant_foreign_keys_are_rejected(self):
        client = self.authenticate(self.owner)
        for field, value in (
            ("location_id", self.other_location.pk),
            ("staff_member_id", self.other_staff_member.pk),
        ):
            response = client.post("/api/blocked-times/", self.payload(**{field: value}))
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn(field, response.data)

    def test_cross_tenant_records_are_isolated(self):
        other = BlockedTime.objects.create(
            tenant=self.other_tenant,
            staff_member=self.other_staff_member,
            location=self.other_location,
            start_at=self.start,
            end_at=self.end,
            reason="Other tenant",
            created_by=self.owner,
        )
        client = self.authenticate(self.owner)

        response = client.get("/api/blocked-times/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, [])
        self.assertEqual(
            client.get(f"/api/blocked-times/{other.pk}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_invalid_range_is_rejected(self):
        response = self.authenticate(self.owner).post(
            "/api/blocked-times/",
            self.payload(start_at=self.end.isoformat(), end_at=self.start.isoformat()),
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("end_at", response.data)

    def test_overlap_filters_require_both_aware_bounds(self):
        first = self.create_blocked_time()
        second = self.create_blocked_time(
            start_at=self.end + timedelta(hours=1),
            end_at=self.end + timedelta(hours=3),
        )
        client = self.authenticate(self.owner)

        response = client.get(
            "/api/blocked-times/",
            {
                "start_at": (self.start + timedelta(minutes=30)).isoformat(),
                "end_at": (self.end - timedelta(minutes=30)).isoformat(),
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([item["id"] for item in response.data], [first.pk])
        self.assertNotIn(second.pk, [item["id"] for item in response.data])

        response = client.get("/api/blocked-times/", {"start_at": self.start.isoformat()})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = client.get(
            "/api/blocked-times/",
            {"start_at": "2026-01-01T09:00:00", "end_at": "2026-01-01T10:00:00Z"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
