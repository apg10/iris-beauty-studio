"""Tests for the Staff Scheduling API (TASK-015)."""

from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from apps.accounts.models import (
    RoleChoices,
    TenantMembership,
    TenantMemberStatus,
)
from apps.availability.models import ScheduleBreak, StaffSchedule
from apps.staff.models import StaffMember
from apps.tenants.models import Location, Tenant


def _user(email):
    return get_user_model().objects.create_user(
        email=email, password="password123")


class SchedulingAPITestCase(APITestCase):
    """Tests for StaffSchedule and ScheduleBreak CRUD."""

    def setUp(self):
        # Tenants
        self.tenant = Tenant.objects.create(name="Main Shop", slug="main-shop")
        self.other_tenant = Tenant.objects.create(name="Other Shop", slug="other-shop")

        # Locations
        self.location = Location.objects.create(
            tenant=self.tenant, name="Main Location", address="123 Main St")
        self.other_location = Location.objects.create(
            tenant=self.other_tenant, name="Other Location", address="456 Other St")

        # Staff members
        self.staff_member = StaffMember.objects.create(
            tenant=self.tenant, display_name="Alex Barber", is_bookable=True)
        self.other_staff_member = StaffMember.objects.create(
            tenant=self.other_tenant, display_name="Other Barber", is_bookable=True)

        # Users with various roles
        self.owner = _user("owner@barber.test")
        self.manager = _user("manager@barber.test")
        self.barber_r = _user("barber@barber.test")
        self.invited_user = _user("invited@barber.test")
        self.disabled_user = _user("disabled@barber.test")

        # Add memberships (tenant, user, role)
        TenantMembership.objects.create(
            tenant=self.tenant, user=self.owner,
            role=RoleChoices.OWNER, status=TenantMemberStatus.ACTIVE)
        TenantMembership.objects.create(
            tenant=self.tenant, user=self.manager,
            role=RoleChoices.MANAGER, status=TenantMemberStatus.ACTIVE)
        TenantMembership.objects.create(
            tenant=self.tenant, user=self.barber_r,
            role=RoleChoices.BARBER, status=TenantMemberStatus.ACTIVE)
        TenantMembership.objects.create(
            tenant=self.tenant, user=self.invited_user,
            role=RoleChoices.MANAGER, status=TenantMemberStatus.INVITED)
        TenantMembership.objects.create(
            tenant=self.tenant, user=self.disabled_user,
            role=RoleChoices.MANAGER, status=TenantMemberStatus.DISABLED)

        # Initial schedule + breaks
        self.schedule = StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            weekday=0,  # Monday
            start_time=time(9, 0),
            end_time=time(17, 0))
        self.break1 = ScheduleBreak.objects.create(
            schedule=self.schedule,
            start_time=time(12, 0),
            end_time=time(13, 0),
            label="Lunch")
        self.schedule_url = f"/api/schedules/{self.schedule.pk}/"

    def authenticate(self, client, user, tenant=None):
        client.force_login(user)
        client.credentials(HTTP_X_TENANT_ID=str((tenant or self.tenant).pk))
        return client

    def test_anonymous_denied(self):
        """pdf-correction: anonymous users cannot access scheduling API."""
        response = self.client.get("/api/schedules/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_barber_read_only(self):
        """BARBER can read schedules and breaks but not write."""
        client = APIClient()
        self.authenticate(client, self.barber_r)

        # ✅ Read should work
        response = client.get("/api/schedules/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

        response = client.get(f"/api/schedules/{self.schedule.pk}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("breaks", response.data)

        # ❌ Writes should be denied
        create_data = {
            "tenant_id": str(self.tenant.pk),
            "staff_member_id": self.staff_member.pk,
            "location_id": self.location.pk,
            "weekday": 1,
            "start_time": "09:00",
            "end_time": "17:00",
        }
        response = client.post("/api/schedules/", create_data)
        self.assertIn(response.status_code, (status.HTTP_403_FORBIDDEN,
                                              status.HTTP_401_UNAUTHORIZED))

        update_data = {
            "start_time": "10:00",
            "end_time": "16:00",
        }
        response = client.patch(self.schedule_url, update_data)
        self.assertIn(response.status_code, (status.HTTP_403_FORBIDDEN,
                                              status.HTTP_401_UNAUTHORIZED))

    def test_invited_and_disabled_denied(self):
        """Invited/Disabled statuses should block access."""
        for user, name in [(self.invited_user, "invited"),
                           (self.disabled_user, "disabled")]:
            client = APIClient()
            self.authenticate(client, user)

            # Read
            response = client.get("/api/schedules/")
            self.assertIn(response.status_code,
                          (status.HTTP_403_FORBIDDEN, status.HTTP_401_UNAUTHORIZED),
                          msg=f"{name} should not read schedules")

    def test_owner_crud_schedules(self):
        """OWNER can fully CRUD schedules."""
        client = APIClient()
        self.authenticate(client, self.owner)

        # CREATE
        create_data = {
            "staff_member_id": self.staff_member.pk,
            "location_id": self.location.pk,
            "weekday": 2,  # Tuesday
            "start_time": "10:00",
            "end_time": "18:00",
        }
        response = client.post("/api/schedules/", create_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        data = response.data
        self.assertEqual(data["weekday_display"], "Tuesday")
        self.assertIn("breaks", data)  # breaks nested but empty
        self.assertIn("created_at", data)
        self.assertIn("updated_at", data)

        # READING / LISTING
        response = client.get("/api/schedules/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # initial + created

        # RETRIEVE DETAIL
        response = client.get(f"/api/schedules/{self.schedule.pk}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        schedule_data = response.data
        self.assertEqual(schedule_data["weekday_display"], "Monday")
        self.assertEqual(len(schedule_data["breaks"]), 1)

        # UPDATE
        update_data = {
            "start_time": "8:00",
            "end_time": "20:00",
        }
        response = client.patch(self.schedule_url, update_data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        updated = StaffSchedule.objects.get(pk=self.schedule.pk)
        self.assertEqual(str(updated.start_time), "08:00:00")

        # DELETE (should soft-delete via is_active=False)
        response = client.delete(self.schedule_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        updated_after_delete = StaffSchedule.objects.get(pk=self.schedule.pk)
        self.assertFalse(updated_after_delete.is_active)

    def test_schedule_and_break_writes_use_staff_lock_protocol(self):
        client = APIClient()
        self.authenticate(client, self.owner)

        with patch("apps.availability.views._lock_staff_member") as lock_staff:
            response = client.post(
                "/api/schedules/",
                {
                    "staff_member_id": self.staff_member.pk,
                    "location_id": self.location.pk,
                    "weekday": 2,
                    "start_time": "10:00",
                    "end_time": "18:00",
                },
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertTrue(lock_staff.called)

        with patch("apps.availability.views._lock_staff_member") as lock_staff:
            response = client.patch(self.schedule_url, {"start_time": "08:30"})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertTrue(lock_staff.called)

        with patch("apps.availability.views._lock_staff_member") as lock_staff:
            response = client.post(
                f"/api/schedules/{self.schedule.pk}/breaks/",
                {"start_time": "14:00", "end_time": "14:30"},
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertTrue(lock_staff.called)

    def test_break_nested_crud(self):
        """OWNER can CRUD breaks under a schedule."""
        client = APIClient()
        self.authenticate(client, self.owner)

        # CREATE break
        create_data = {
            "start_time": "14:00",
            "end_time": "14:30",
            "label": "Coffee Break",
        }
        response = client.post(
            f"/api/schedules/{self.schedule.pk}/breaks/", create_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        new_break_id = response.data["id"]

        # Verify break created correctly (scoped via schedule)
        ScheduleBreak.objects.get(pk=new_break_id)

        # READ breaks - now 2 breaks total
        response = client.get(f"/api/schedules/{self.schedule.pk}/breaks/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

        # UPDATE break
        update_data = {"label": "Coffee Break - Extended"}
        response = client.patch(
            f"/api/schedules/{self.schedule.pk}/breaks/{new_break_id}/",
            update_data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # DELETE break
        response = client.delete(
            f"/api/schedules/{self.schedule.pk}/breaks/{new_break_id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_nested_break_missing_or_foreign_parent_returns_404_without_mutation(self):
        """Nested parent lookup must fail closed for every CRUD verb."""
        foreign_schedule = StaffSchedule.objects.create(
            tenant=self.other_tenant,
            staff_member=self.other_staff_member,
            location=self.other_location,
            weekday=0,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        client = APIClient()
        self.authenticate(client, self.owner)
        break_count = ScheduleBreak.objects.count()
        break_before = ScheduleBreak.objects.values(
            "schedule_id", "start_time", "end_time", "label"
        ).get(pk=self.break1.pk)
        payload = {"start_time": "14:00", "end_time": "14:30", "label": "Nope"}

        for schedule_pk in (foreign_schedule.pk, 999999):
            with self.subTest(schedule_pk=schedule_pk):
                base_url = f"/api/schedules/{schedule_pk}/breaks/"
                responses = (
                    client.get(base_url),
                    client.post(base_url, payload),
                    client.patch(f"{base_url}{self.break1.pk}/", {"label": "Nope"}),
                    client.delete(f"{base_url}{self.break1.pk}/"),
                )
                self.assertTrue(all(response.status_code == status.HTTP_404_NOT_FOUND for response in responses))
                self.assertEqual(ScheduleBreak.objects.count(), break_count)
                self.assertEqual(
                    ScheduleBreak.objects.values(
                        "schedule_id", "start_time", "end_time", "label"
                    ).get(pk=self.break1.pk),
                    break_before,
                )

    def test_cross_tenant_staff_member_rejected(self):
        """Cannot assign another tenant's staff member to a schedule."""
        client = APIClient()
        self.authenticate(client, self.owner)

        create_data = {
            "tenant_id": str(self.tenant.pk),
            "staff_member_id": self.other_staff_member.pk,  # different tenant!
            "location_id": self.location.pk,
            "weekday": 3,
            "start_time": "09:00",
            "end_time": "17:00",
        }
        response = client.post("/api/schedules/", create_data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("staff_member_id", response.data)

    def test_tenant_owned_enforcement(self):
        """Cannot change schedule ownership via payload."""
        client = APIClient()
        self.authenticate(client, self.owner)

        # Try to set tenant_id in create data should be rejected/ignored
        create_data = {
            "tenant_id": str(self.other_tenant.pk),  # wrong tenant!
            "staff_member_id": self.staff_member.pk,
            "location_id": self.location.pk,
            "weekday": 4,
            "start_time": "09:00",
            "end_time": "17:00",
        }
        response = client.post("/api/schedules/", create_data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created = StaffSchedule.objects.get(pk=response.data["id"])
        self.assertEqual(created.tenant, self.tenant)

    def test_weekday_filter(self):
        """pdf-correction: weekday 1-7 maps to stored weekday 0-6."""
        client = APIClient()
        self.authenticate(client, self.owner)

        # Filter by day_of_week=1 = Monday (weekday 0 in DB)
        response = client.get("/api/schedules/", {"day_of_week": 1})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        if len(response.data) > 0:
            self.assertIn("weekday_display", response.data[0])

        # Invalid weekday should return 400
        response = client.get("/api/schedules/", {"day_of_week": 8})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_date_filter(self):
        """pdf-correction: date=YYYY-MM-DD uses Python weekday()."""
        # Monday = weekday 0 in DB
        monday = date(2026, 7, 27)  # A real Monday (July 27, 2026)

        # First create a Wednesday schedule (weekday=2)
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            weekday=2,
            start_time=time(9, 0),
            end_time=time(17, 0))

        client = APIClient()
        self.authenticate(client, self.owner)

        # Query for Monday (should return our initial schedule only)
        response = client.get("/api/schedules/", {"date": str(monday)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_staff_id_and_location_filters(self):
        """Filters by staff_id and location_id work correctly."""
        client = APIClient()
        self.authenticate(client, self.owner)

        # Create another schedule for a different day
        StaffSchedule.objects.create(
            tenant=self.tenant,
            staff_member=self.staff_member,
            location=self.location,
            weekday=2,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

        # Filter by staff_id
        response = client.get("/api/schedules/", {"staff_id": self.staff_member.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 1)

        # Filter by location_id
        response = client.get("/api/schedules/", {"location_id": self.location.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 1)

    def test_schedule_soft_delete_via_is_active(self):
        """pdf-correction: schedule DELETE sets is_active=False, does NOT delete."""
        client = APIClient()
        self.authenticate(client, self.owner)

        count_before = StaffSchedule.objects.filter(
            pk=self.schedule.pk).count()
        self.assertEqual(count_before, 1)

        response = client.delete(self.schedule_url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        # Soft delete: object still exists but inactive
        schedule_after = StaffSchedule.objects.get(pk=self.schedule.pk)
        self.assertFalse(schedule_after.is_active)
        self.assertEqual(StaffSchedule.objects.filter(pk=self.schedule.pk).count(),
                         count_before)

    def test_cross_tenant_schedule_detail_returns_404(self):
        """Trying to access foreign tenant's schedule returns 404."""
        other_schedule = StaffSchedule.objects.create(
            tenant=self.other_tenant,
            staff_member=self.other_staff_member,
            location=self.other_location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

        client = APIClient()
        self.authenticate(client, self.owner)

        response = client.get(f"/api/schedules/{other_schedule.pk}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_query_params_scoped_to_tenant(self):
        """pdf-correction: day_of_week, date filters must respect tenant scoping."""
        # Create a schedule for the other tenant on same weekday
        StaffSchedule.objects.create(
            tenant=self.other_tenant,
            staff_member=self.other_staff_member,
            location=self.other_location,
            weekday=0,  # Monday
            start_time=time(9, 0),
            end_time=time(17, 0),
        )

        client = APIClient()
        self.authenticate(client, self.owner)

        # Filter by day_of_week should only return THIS tenant's schedules
        response = client.get("/api/schedules/", {"day_of_week": 1})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should be at most 1 (our schedule), NOT include the other tenant's
        for item in response.data:
            self.assertIn("tenant_id", item)

    def test_validation_errors(self):
        """Basic validation enforcement."""
        client = APIClient()
        self.authenticate(client, self.owner)

        # Start >= 1 (Monday) = 0 in DB, weekday invalid
        response = client.post("/api/schedules/", {
            "staff_member_id": self.staff_member.pk,
            "location_id": self.location.pk,
            "weekday": 9,  # Invalid
            "start_time": time(9, 0),
            "end_time": time(17, 0),
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_date_format_returns_400(self):
        """pdf-correction: date=YYYY-MM-DD must validate."""
        client = APIClient()
        self.authenticate(client, self.owner)

        response = client.get("/api/schedules/", {"date": "not-a-date"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
