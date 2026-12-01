"""API tests: python manage.py test"""
import os
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Profile
from warehouse.models import Location, Pallet, PalletStatus, Shuttle, ShuttleStatus
from warehouse.services import daily_occupancy

EVAL_ENV = {
    "EVAL_ADMIN_USERNAME": "demo_admin",
    "EVAL_ADMIN_PASSWORD": "Admin-pass-12345",
    "EVAL_AUDITOR_USERNAME": "demo_auditor",
    "EVAL_AUDITOR_PASSWORD": "Audit-pass-12345",
    "EVAL_TECHNICIAN_USERNAME": "demo_technician",
    "EVAL_TECHNICIAN_PASSWORD": "Tech-pass-123456",
}


def seed(**extra_env):
    with mock.patch.dict(os.environ, {**EVAL_ENV, **extra_env}):
        call_command("seed_demo", stdout=StringIO())


class Base(TestCase):
    def setUp(self):
        seed()

    def client_for(self, username):
        client = APIClient()
        client.force_authenticate(User.objects.get(username=username))
        return client

    def free_code(self):
        occupied = set(Pallet.objects.filter(status=PalletStatus.IN_STOCK).values_list("location__code", flat=True))
        return next(f"{c}{r}" for r in range(1, 6) for c in "ABCDE" if f"{c}{r}" != "A1" and f"{c}{r}" not in occupied)

    def load(self, client, location, number="T-1", barcode="BC-0001", qty=5):
        return client.post(
            "/api/operations/load/",
            {"pallet_number": number, "barcode": barcode, "product_name": "Thing", "quantity": qty, "location": location},
            format="json",
        )


class SeedTests(TestCase):
    def test_seed_is_idempotent_and_never_duplicates(self):
        seed()
        counts = (User.objects.count(), Pallet.objects.count(), Shuttle.objects.count())
        seed()
        self.assertEqual(counts, (User.objects.count(), Pallet.objects.count(), Shuttle.objects.count()))
        self.assertEqual(Profile.objects.get(user__username="demo_auditor").role, "auditor")

    def test_seed_updates_password_from_env(self):
        seed()
        seed(EVAL_AUDITOR_PASSWORD="Changed-pass-9999")
        self.assertTrue(User.objects.get(username="demo_auditor").check_password("Changed-pass-9999"))

    def test_history_skipped_when_real_data_exists(self):
        # Pre-existing (non-demo) stock: seed must not add sample history around it.
        b2 = Location.objects.create(code="B2", column="B", row=2)
        Pallet.objects.create(
            pallet_number="REAL-1", barcode="REAL-0001", product_name="Real goods", quantity=1,
            location=b2, last_location=b2, loaded_at=timezone.now(),
        )
        seed()
        self.assertEqual(list(Pallet.objects.values_list("pallet_number", flat=True)), ["REAL-1"])
        self.assertEqual(Location.objects.count(), 25)


class OperationTests(Base):
    def test_load_and_unload_round_trip(self):
        tech = self.client_for("demo_technician")
        code = self.free_code()
        res = self.load(tech, code.lower(), number=" t-1 ")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["pallet"]["pallet_number"], "T-1")
        self.assertEqual(res.data["pallet"]["location"], code)

        pallet_id = res.data["pallet"]["id"]
        res = tech.post("/api/operations/unload/", {"location": code, "pallet_id": pallet_id}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        pallet = Pallet.objects.get(pk=pallet_id)
        self.assertEqual(pallet.status, PalletStatus.UNLOADED)
        self.assertIsNone(pallet.location)
        self.assertEqual(pallet.movements.count(), 2)

    def test_conflicts(self):
        tech = self.client_for("demo_technician")
        code = self.free_code()
        self.assertEqual(self.load(tech, code).status_code, 201)
        self.assertEqual(self.load(tech, code, number="T-2", barcode="BC-0002").data["code"], "location_occupied")
        other = self.free_code()
        self.assertEqual(self.load(tech, other, barcode="BC-0003").data["code"], "duplicate_pallet_number")
        self.assertEqual(self.load(tech, other, number="T-3").data["code"], "duplicate_barcode")
        self.assertEqual(self.load(tech, "A1", number="T-4", barcode="BC-4").status_code, 400)
        self.assertEqual(self.load(tech, other, number="T-5", barcode="BC-5", qty=0).status_code, 400)

    def test_unload_guards(self):
        tech = self.client_for("demo_technician")
        free = self.free_code()
        res = tech.post("/api/operations/unload/", {"location": free}, format="json")
        self.assertEqual(res.data["code"], "location_empty")
        occupied = Pallet.objects.filter(status=PalletStatus.IN_STOCK).first()
        res = tech.post(
            "/api/operations/unload/", {"location": occupied.location.code, "pallet_id": occupied.id + 999}, format="json"
        )
        self.assertEqual(res.data["code"], "pallet_changed")

    def test_operations_blocked_when_shuttle_unavailable(self):
        Shuttle.objects.update(status=ShuttleStatus.ERROR)
        res = self.load(self.client_for("demo_technician"), self.free_code())
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data["code"], "shuttle_unavailable")


class PermissionTests(Base):
    def test_role_matrix(self):
        auditor = self.client_for("demo_auditor")
        tech = self.client_for("demo_technician")
        admin = self.client_for("demo_admin")
        self.assertEqual(self.load(auditor, self.free_code()).status_code, 403)
        self.assertEqual(tech.get("/api/dashboard/").status_code, 403)
        self.assertEqual(tech.get("/api/users/").status_code, 403)
        self.assertEqual(auditor.get("/api/users/").status_code, 403)
        self.assertEqual(auditor.get("/api/dashboard/").status_code, 200)
        self.assertEqual(admin.get("/api/dashboard/").status_code, 200)
        self.assertEqual(self.load(admin, self.free_code()).status_code, 201)
        for c in (auditor, tech, admin):
            self.assertEqual(c.get("/api/shuttle/").status_code, 200)
            self.assertEqual(c.get("/api/warehouse/map/").status_code, 200)
        self.assertEqual(APIClient().get("/api/warehouse/map/").status_code, 401)

    def test_deactivated_user_loses_access_immediately(self):
        admin = self.client_for("demo_admin")
        res = admin.post("/api/users/", {"username": "temp", "password": "Temp-pass-12345", "role": "technician"}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        login = APIClient().post("/api/auth/login/", {"username": "temp", "password": "Temp-pass-12345"}, format="json")
        token = login.data["token"]
        admin.patch(f"/api/users/{res.data['id']}/", {"is_active": False}, format="json")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.get("/api/auth/me/").status_code, 401)

    def test_admin_cannot_modify_self_or_create_admins(self):
        admin = self.client_for("demo_admin")
        me = User.objects.get(username="demo_admin")
        self.assertEqual(admin.patch(f"/api/users/{me.id}/", {"is_active": False}, format="json").status_code, 403)
        res = admin.post("/api/users/", {"username": "x2", "password": "Temp-pass-12345", "role": "admin"}, format="json")
        self.assertEqual(res.status_code, 400)


class HistoryTests(Base):
    def test_today_matches_live_and_has_seven_days(self):
        history = daily_occupancy(7)
        self.assertEqual(len(history), 7)
        self.assertTrue(history[-1]["is_today"])
        self.assertEqual(history[-1]["occupied"], Pallet.objects.filter(status=PalletStatus.IN_STOCK).count())
        self.assertEqual([p["occupied"] for p in history[:-1]], [12, 15, 13, 17, 19, 15])

    def test_end_of_day_definition(self):
        tech = self.client_for("demo_technician")
        before = daily_occupancy(7)
        self.load(tech, self.free_code())
        after = daily_occupancy(7)
        # Only today's value changes; past days are history.
        self.assertEqual([p["occupied"] for p in before[:-1]], [p["occupied"] for p in after[:-1]])
        self.assertEqual(after[-1]["occupied"], before[-1]["occupied"] + 1)
