from django.contrib import admin

from .models import Location, Pallet, Shuttle, StockMovement


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("code", "row", "column", "is_transfer_point")


@admin.register(Pallet)
class PalletAdmin(admin.ModelAdmin):
    list_display = ("pallet_number", "barcode", "product_name", "quantity", "status", "location", "loaded_at", "unloaded_at")
    list_filter = ("status",)
    search_fields = ("pallet_number", "barcode", "product_name")


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("created_at", "movement_type", "pallet", "from_location", "to_location", "performed_by")
    list_filter = ("movement_type",)


@admin.register(Shuttle)
class ShuttleAdmin(admin.ModelAdmin):
    # Status/battery can be edited here (e.g. set "error" to see operations blocked).
    list_display = ("identifier", "status", "battery_percent", "last_location", "last_operation_at")
