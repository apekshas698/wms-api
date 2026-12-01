"""Warehouse domain model.

Single source of truth: a `Pallet` row records when it was loaded and (if it
has left) when it was unloaded. Current occupancy AND the 7-day history chart
are both derived from these timestamps, so they can never disagree.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

COLUMNS = "ABCDE"
ROWS = range(1, 6)
TRANSFER_POINT = "A1"


def all_location_codes() -> list:
    """Row-major order: A1, B1, ... E1, A2, ... E5."""
    return [f"{col}{row}" for row in ROWS for col in COLUMNS]


class Location(models.Model):
    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    is_transfer_point = models.BooleanField(default=False)

    class Meta:
        ordering = ["row", "column"]

    def __str__(self) -> str:
        return self.code


class PalletStatus(models.TextChoices):
    IN_STOCK = "in_stock", "In stock"
    UNLOADED = "unloaded", "Unloaded"


class Pallet(models.Model):
    """One physical pallet visit to the warehouse.

    Unloading does not delete the row; it marks it UNLOADED and clears the
    location, keeping an audit trail and the data for historical occupancy.
    The same pallet number / barcode may therefore appear again later, but
    never twice in stock at the same time (enforced by DB constraints).
    """

    pallet_number = models.CharField(max_length=32)
    barcode = models.CharField(max_length=64)
    product_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100000)]
    )
    status = models.CharField(
        max_length=10, choices=PalletStatus.choices, default=PalletStatus.IN_STOCK
    )
    # Current storage location while in stock; null once unloaded.
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="pallets"
    )
    # Where it was stored - kept after unload for history/inspection.
    last_location = models.ForeignKey(
        Location, on_delete=models.PROTECT, related_name="+"
    )
    loaded_at = models.DateTimeField()
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-loaded_at"]
        constraints = [
            # One pallet per storage location.
            models.UniqueConstraint(
                fields=["location"],
                condition=Q(status="in_stock"),
                name="one_pallet_per_location",
            ),
            models.UniqueConstraint(
                fields=["pallet_number"],
                condition=Q(status="in_stock"),
                name="unique_in_stock_pallet_number",
            ),
            models.UniqueConstraint(
                fields=["barcode"],
                condition=Q(status="in_stock"),
                name="unique_in_stock_barcode",
            ),
            # Status and location must agree.
            models.CheckConstraint(
                check=(Q(status="in_stock", location__isnull=False, unloaded_at__isnull=True))
                | (Q(status="unloaded", location__isnull=True, unloaded_at__isnull=False)),
                name="status_matches_location",
            ),
            models.CheckConstraint(check=Q(quantity__gte=1), name="quantity_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.pallet_number} @ {self.location or '-'}"


class MovementType(models.TextChoices):
    LOAD = "load", "Load"
    UNLOAD = "unload", "Unload"


class StockMovement(models.Model):
    """Append-only log of every shuttle operation (who / what / where / when)."""

    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=10, choices=MovementType.choices)
    from_location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    to_location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at", "-id"]


class ShuttleStatus(models.TextChoices):
    IDLE = "idle", "Idle"
    BUSY = "busy", "Busy"
    CHARGING = "charging", "Charging"
    ERROR = "error", "Error"
    OFFLINE = "offline", "Offline"


class Shuttle(models.Model):
    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=10, choices=ShuttleStatus.choices, default=ShuttleStatus.IDLE)
    battery_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    # Informational: where the shuttle was last sent and when (set by load/unload).
    last_location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    last_operation_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(battery_percent__gte=0) & Q(battery_percent__lte=100),
                name="battery_percent_range",
            )
        ]

    def __str__(self) -> str:
        return self.identifier
