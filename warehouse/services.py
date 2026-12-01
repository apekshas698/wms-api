"""Warehouse operations and read models.

All state-changing rules live here (not in views) so they are applied the same
way by the API, the seed command and tests.

Concurrency: there is ONE shuttle, so operations are naturally sequential.
Each operation runs in a DB transaction whose first statement is an UPDATE of
the shuttle row ("claiming" the shuttle). That write takes a row lock on
Postgres and the database write lock on SQLite *before* anything is read, so a
competing request waits (up to the DB timeout) and then sees the new state
instead of reading stale data. The partial unique constraints on `Pallet`
remain the final guard - an IntegrityError becomes a 409 Conflict.
"""
import datetime as dt
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .exceptions import WarehouseConflict
from .models import (
    TRANSFER_POINT,
    Location,
    MovementType,
    Pallet,
    PalletStatus,
    Shuttle,
    ShuttleStatus,
    StockMovement,
)

# Shuttle states in which no operation can be dispatched.
UNAVAILABLE_SHUTTLE_STATES = {ShuttleStatus.ERROR, ShuttleStatus.OFFLINE}


def _transfer_point() -> Location:
    return Location.objects.get(code=TRANSFER_POINT)


def _claim_shuttle() -> Shuttle:
    """Lock the shuttle for this transaction and check it can operate.

    Must be the first statement inside transaction.atomic() - see module doc.
    """
    Shuttle.objects.all().update(updated_at=timezone.now())
    shuttle = Shuttle.objects.order_by("id").first()
    if shuttle is None:
        raise WarehouseConflict("No shuttle is configured.", "shuttle_missing")
    if shuttle.status in UNAVAILABLE_SHUTTLE_STATES:
        raise WarehouseConflict(
            f"Shuttle {shuttle.identifier} is {shuttle.get_status_display().lower()}; "
            "operations are paused.",
            "shuttle_unavailable",
        )
    return shuttle


def _get_storage_location(code: str, for_update: bool = False) -> Location:
    qs = Location.objects.select_for_update() if for_update else Location.objects
    location = qs.filter(code=code).first()
    if location is None:
        raise WarehouseConflict(f"Location {code} does not exist.", "location_not_found")
    if location.is_transfer_point:
        raise WarehouseConflict(
            f"{code} is the transfer point and cannot store pallets.", "transfer_point"
        )
    return location


def _record(pallet, movement_type, from_loc, to_loc, user, when, shuttle):
    StockMovement.objects.create(
        pallet=pallet,
        movement_type=movement_type,
        from_location=from_loc,
        to_location=to_loc,
        performed_by=user,
        created_at=when,
    )
    shuttle.last_location = to_loc
    shuttle.last_operation_at = when
    shuttle.save(update_fields=["last_location", "last_operation_at", "updated_at"])


def load_pallet(*, user, pallet_number, barcode, product_name, quantity, location_code) -> Pallet:
    """Palletise at A1 and move the pallet to a free storage location."""
    try:
        with transaction.atomic():
            shuttle = _claim_shuttle()
            location = _get_storage_location(location_code, for_update=True)

            if Pallet.objects.filter(location=location, status=PalletStatus.IN_STOCK).exists():
                raise WarehouseConflict(
                    f"Location {location.code} is already occupied.", "location_occupied"
                )
            if Pallet.objects.filter(pallet_number=pallet_number, status=PalletStatus.IN_STOCK).exists():
                raise WarehouseConflict(
                    f"Pallet {pallet_number} is already in stock.", "duplicate_pallet_number"
                )
            if Pallet.objects.filter(barcode=barcode, status=PalletStatus.IN_STOCK).exists():
                raise WarehouseConflict(
                    f"Barcode {barcode} is already in stock.", "duplicate_barcode"
                )

            now = timezone.now()
            pallet = Pallet.objects.create(
                pallet_number=pallet_number,
                barcode=barcode,
                product_name=product_name,
                quantity=quantity,
                location=location,
                last_location=location,
                loaded_at=now,
                loaded_by=user,
            )
            _record(pallet, MovementType.LOAD, _transfer_point(), location, user, now, shuttle)
            return pallet
    except IntegrityError:
        # Another request won the race between our checks and the insert.
        raise WarehouseConflict(
            "Another operation changed this location or pallet at the same time. "
            "Refresh and try again.",
            "concurrent_update",
        )


def unload_pallet(*, user, location_code, expected_pallet_id=None) -> Pallet:
    """Return the pallet at `location_code` to A1; it leaves warehouse stock.

    `expected_pallet_id` (sent by the UI) guards against unloading a pallet the
    user never saw - e.g. if someone else swapped it since their map refreshed.
    """
    with transaction.atomic():
        shuttle = _claim_shuttle()
        location = _get_storage_location(location_code, for_update=True)
        pallet = (
            Pallet.objects.select_for_update()
            .filter(location=location, status=PalletStatus.IN_STOCK)
            .first()
        )
        if pallet is None:
            raise WarehouseConflict(f"Location {location.code} is already empty.", "location_empty")
        if expected_pallet_id is not None and pallet.id != expected_pallet_id:
            raise WarehouseConflict(
                f"The pallet at {location.code} changed since you selected it. Refresh and try again.",
                "pallet_changed",
            )

        now = timezone.now()
        pallet.status = PalletStatus.UNLOADED
        pallet.location = None
        pallet.unloaded_at = now
        pallet.unloaded_by = user
        pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
        _record(pallet, MovementType.UNLOAD, location, _transfer_point(), user, now, shuttle)
        return pallet


# --- Read models ---------------------------------------------------------

def storage_capacity() -> int:
    return Location.objects.filter(is_transfer_point=False).count()


def occupied_at(moment: dt.datetime) -> int:
    """Number of pallets in storage at an instant, derived from pallet timestamps."""
    return (
        Pallet.objects.filter(loaded_at__lte=moment)
        .filter(Q(unloaded_at__isnull=True) | Q(unloaded_at__gt=moment))
        .count()
    )


def daily_occupancy(days: int = 7) -> list:
    """Occupancy for the last `days` calendar days (warehouse time zone).

    Daily value = occupied storage locations at the END of that day
    (23:59:59.999999 local time). For today the value is "as of now", so the
    last point always equals the live map.
    """
    now = timezone.localtime()
    capacity = storage_capacity()
    today = now.date()
    points = []
    for offset in range(days - 1, -1, -1):
        day = today - dt.timedelta(days=offset)
        end_of_day = timezone.make_aware(dt.datetime.combine(day, dt.time.max))
        as_of = min(end_of_day, now)
        occupied = occupied_at(as_of)
        points.append(
            {
                "date": day.isoformat(),
                "occupied": occupied,
                "free": capacity - occupied,
                "capacity": capacity,
                "as_of": as_of.isoformat(),
                "is_today": day == today,
            }
        )
    return points
