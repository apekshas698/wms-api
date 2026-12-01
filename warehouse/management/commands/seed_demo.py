"""Idempotent demo/evaluation setup.

    python manage.py seed_demo

Safe to run any number of times:
  * the 25 locations and the shuttle are created only if missing;
  * demo accounts are created or updated (role, active flag, password) from
    EVAL_* environment variables - never duplicated, never given a default
    password;
  * sample history is generated only when the pallet table is EMPTY, so it
    never mixes with or overwrites real (non-demo) stock data.

Nothing is ever deleted by this command.
"""
import datetime as dt
import os
import random

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import Profile, Role
from warehouse.models import (
    COLUMNS,
    ROWS,
    TRANSFER_POINT,
    Location,
    MovementType,
    Pallet,
    PalletStatus,
    Shuttle,
    ShuttleStatus,
    StockMovement,
)

DEMO_ACCOUNTS = [
    # (role, username env var, password env var, default username)
    (Role.ADMIN, "EVAL_ADMIN_USERNAME", "EVAL_ADMIN_PASSWORD", "demo_admin"),
    (Role.AUDITOR, "EVAL_AUDITOR_USERNAME", "EVAL_AUDITOR_PASSWORD", "demo_auditor"),
    (Role.TECHNICIAN, "EVAL_TECHNICIAN_USERNAME", "EVAL_TECHNICIAN_PASSWORD", "demo_technician"),
]

PRODUCTS = [
    "Steel bolts M8",
    "Copper wire 2.5mm",
    "Ceramic tiles 30x30",
    "LED panel 40W",
    "PVC pipe 2in",
    "Hydraulic oil 20L",
    "Packing tape",
    "Safety gloves",
    "Cement bags 50kg",
    "Paint primer 10L",
]

# History plan: occupied storage locations at the end of each of the last six
# days (day -6 .. day -1). Today has no generated events, so today's value is
# the final plan value until users change stock.
INITIAL_OCCUPIED = 10
END_OF_DAY_PLAN = [12, 15, 13, 17, 19, 15]
UNLOADS_PER_DAY = 2
RANDOM_SEED = 2026  # fixed => identical layout on every fresh database


class Command(BaseCommand):
    help = "Create/refresh demo accounts, warehouse locations, shuttle and sample history (idempotent)."

    def handle(self, *args, **options):
        with transaction.atomic():
            self._seed_locations()
            self._seed_shuttle()
            technician = self._seed_accounts()
            self._seed_history(technician)
        self.stdout.write(self.style.SUCCESS("seed_demo complete."))

    # --- locations / shuttle ------------------------------------------
    def _seed_locations(self):
        created = 0
        for row in ROWS:
            for col in COLUMNS:
                code = f"{col}{row}"
                _, was_created = Location.objects.get_or_create(
                    code=code,
                    defaults={"column": col, "row": row, "is_transfer_point": code == TRANSFER_POINT},
                )
                created += was_created
        self.stdout.write(f"Locations: {created} created, {Location.objects.count()} total.")

    def _seed_shuttle(self):
        _, created = Shuttle.objects.get_or_create(
            identifier="SH-01",
            defaults={"status": ShuttleStatus.IDLE, "battery_percent": 87},
        )
        self.stdout.write(f"Shuttle SH-01: {'created' if created else 'already present'}.")

    # --- accounts -----------------------------------------------------
    def _seed_accounts(self):
        technician = None
        for role, user_var, pass_var, default_username in DEMO_ACCOUNTS:
            username = os.environ.get(user_var, "").strip() or default_username
            password = os.environ.get(pass_var)
            user = User.objects.filter(username=username).first()

            if user is None and not password:
                self.stdout.write(
                    self.style.WARNING(f"Skipping {username}: set {pass_var} to create this account.")
                )
                continue
            if user is None:
                user = User(username=username)
                action = "created"
            else:
                action = "updated"

            user.is_active = True
            # Admin role also unlocks Django's /django-admin/ for inspection.
            user.is_staff = role == Role.ADMIN
            user.is_superuser = role == Role.ADMIN
            if password:
                user.set_password(password)
            user.save()
            Profile.objects.update_or_create(user=user, defaults={"role": role})
            self.stdout.write(
                f"Account {username} ({role}): {action}"
                + ("" if password else " (password unchanged - env var not set)")
                + "."
            )
            if role == Role.TECHNICIAN:
                technician = user
        return technician

    # --- history ------------------------------------------------------
    def _seed_history(self, technician):
        if Pallet.objects.exists():
            self.stdout.write("Sample history: skipped (pallet data already exists).")
            return

        rng = random.Random(RANDOM_SEED)
        locations = {loc.code: loc for loc in Location.objects.all()}
        transfer = locations[TRANSFER_POINT]
        storage_codes = [c for c in locations if c != TRANSFER_POINT]
        today = timezone.localdate()
        counter = {"n": 0}
        occupied = {}  # code -> Pallet

        def at(day_offset: int, hour: int, minute: int) -> dt.datetime:
            """Local time on a past day; minutes beyond 59 roll into later hours."""
            day = today + dt.timedelta(days=day_offset)
            start = timezone.make_aware(dt.datetime.combine(day, dt.time(hour, 0)))
            return start + dt.timedelta(minutes=minute)

        def load(code: str, when: dt.datetime):
            counter["n"] += 1
            n = counter["n"]
            pallet = Pallet.objects.create(
                pallet_number=f"PLT-{1000 + n}",
                barcode=f"8901{n:09d}",
                product_name=rng.choice(PRODUCTS),
                quantity=rng.randint(10, 400),
                status=PalletStatus.IN_STOCK,
                location=locations[code],
                last_location=locations[code],
                loaded_at=when,
                loaded_by=technician,
            )
            StockMovement.objects.create(
                pallet=pallet, movement_type=MovementType.LOAD, from_location=transfer,
                to_location=locations[code], performed_by=technician, created_at=when,
            )
            occupied[code] = pallet

        def unload(code: str, when: dt.datetime):
            pallet = occupied.pop(code)
            pallet.status = PalletStatus.UNLOADED
            pallet.location = None
            pallet.unloaded_at = when
            pallet.unloaded_by = technician
            pallet.save()
            StockMovement.objects.create(
                pallet=pallet, movement_type=MovementType.UNLOAD, from_location=locations[code],
                to_location=transfer, performed_by=technician, created_at=when,
            )

        # Stock that was already present before the 7-day window.
        for code in rng.sample(storage_codes, INITIAL_OCCUPIED):
            load(code, at(-9, 9, 0))

        for index, target in enumerate(END_OF_DAY_PLAN):
            day_offset = index - len(END_OF_DAY_PLAN)  # -6 .. -1
            minute = 0
            # Unload a couple of pallets every day, more if the plan goes down.
            unloads = max(UNLOADS_PER_DAY, len(occupied) - target)
            for code in rng.sample(sorted(occupied), unloads):
                unload(code, at(day_offset, 9, minute))
                minute += 20
            free = [c for c in storage_codes if c not in occupied]
            to_load = target - len(occupied)
            for code in rng.sample(free, to_load):
                load(code, at(day_offset, 11, minute))
                minute += 25

        shuttle = Shuttle.objects.order_by("id").first()
        last = StockMovement.objects.order_by("-created_at").first()
        if shuttle and last:
            shuttle.last_location = last.to_location
            shuttle.last_operation_at = last.created_at
            shuttle.save()
        self.stdout.write(
            f"Sample history: {counter['n']} pallets generated; {len(occupied)} currently in stock."
        )
