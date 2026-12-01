from django.db import connection
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAnyRole, IsAuditorOrAdmin, IsTechnicianOrAdmin

from . import services
from .models import Location, Pallet, PalletStatus, Shuttle, StockMovement
from .serializers import (
    LoadSerializer,
    MovementSerializer,
    PalletSerializer,
    ShuttleSerializer,
    UnloadSerializer,
)


def health(request):
    """Unauthenticated readiness probe: OK once the DB is reachable and seeded."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        locations = Location.objects.count()
    except Exception:  # noqa: BLE001 - any DB failure means "not ready"
        return JsonResponse({"status": "error", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "locations": locations})


def _in_stock():
    return Pallet.objects.filter(status=PalletStatus.IN_STOCK).select_related(
        "location", "last_location", "loaded_by", "unloaded_by"
    )


def _map_payload():
    pallets = {p.location_id: p for p in _in_stock()}
    cells = []
    for loc in Location.objects.all():
        pallet = pallets.get(loc.id)
        if loc.is_transfer_point:
            state = "transfer"
        else:
            state = "occupied" if pallet else "free"
        cells.append(
            {
                "code": loc.code,
                "column": loc.column,
                "row": loc.row,
                "is_transfer_point": loc.is_transfer_point,
                "state": state,
                "pallet": PalletSerializer(pallet).data if pallet else None,
            }
        )
    capacity = sum(1 for c in cells if not c["is_transfer_point"])
    occupied = sum(1 for c in cells if c["state"] == "occupied")
    return {
        "locations": cells,
        "summary": {"capacity": capacity, "occupied": occupied, "free": capacity - occupied},
    }


class WarehouseMapView(APIView):
    """Whole floor in one call - the UI polls this every few seconds."""

    permission_classes = [IsAnyRole]

    def get(self, request):
        return Response(_map_payload())


class PalletListView(APIView):
    permission_classes = [IsAnyRole]

    def get(self, request):
        status_filter = request.query_params.get("status", PalletStatus.IN_STOCK)
        qs = Pallet.objects.select_related("location", "last_location", "loaded_by", "unloaded_by")
        if status_filter != "all":
            if status_filter not in PalletStatus.values:
                return Response(
                    {"detail": "status must be in_stock, unloaded or all.", "code": "validation_error"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            qs = qs.filter(status=status_filter)
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(pallet_number__icontains=search)
                | Q(barcode__icontains=search)
                | Q(product_name__icontains=search)
            )
        return Response(PalletSerializer(qs[:500], many=True).data)


class PalletDetailView(APIView):
    permission_classes = [IsAnyRole]

    def get(self, request, pk):
        pallet = Pallet.objects.select_related("location", "last_location").filter(pk=pk).first()
        if pallet is None:
            return Response({"detail": "Pallet not found.", "code": "not_found"}, status=404)
        data = PalletSerializer(pallet).data
        data["movements"] = MovementSerializer(
            pallet.movements.select_related("from_location", "to_location", "performed_by", "pallet"),
            many=True,
        ).data
        return Response(data)


class LoadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request):
        serializer = LoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        pallet = services.load_pallet(
            user=request.user,
            pallet_number=d["pallet_number"],
            barcode=d["barcode"],
            product_name=d["product_name"],
            quantity=d["quantity"],
            location_code=d["location"],
        )
        return Response(
            {
                "detail": f"Pallet {pallet.pallet_number} stored at {pallet.location.code}.",
                "pallet": PalletSerializer(pallet).data,
                "map": _map_payload(),
            },
            status=status.HTTP_201_CREATED,
        )


class UnloadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request):
        serializer = UnloadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        d = serializer.validated_data
        pallet = services.unload_pallet(
            user=request.user,
            location_code=d["location"],
            expected_pallet_id=d.get("pallet_id"),
        )
        return Response(
            {
                "detail": f"Pallet {pallet.pallet_number} unloaded from "
                f"{pallet.last_location.code} to A1 and removed from stock.",
                "pallet": PalletSerializer(pallet).data,
                "map": _map_payload(),
            }
        )


class MovementListView(APIView):
    permission_classes = [IsAnyRole]

    def get(self, request):
        try:
            limit = max(1, min(int(request.query_params.get("limit", 20)), 200))
        except ValueError:
            limit = 20
        qs = StockMovement.objects.select_related(
            "pallet", "from_location", "to_location", "performed_by"
        )[:limit]
        return Response(MovementSerializer(qs, many=True).data)


class ShuttleView(APIView):
    permission_classes = [IsAnyRole]

    def get(self, request):
        shuttle = Shuttle.objects.select_related("last_location").order_by("id").first()
        if shuttle is None:
            return Response({"detail": "No shuttle configured.", "code": "not_found"}, status=404)
        return Response(ShuttleSerializer(shuttle).data)


class DashboardView(APIView):
    """Auditor/admin inspection data: live counts, 7-day history, breakdowns."""

    permission_classes = [IsAuditorOrAdmin]

    def get(self, request):
        current = _map_payload()["summary"]
        in_stock = _in_stock()
        totals = in_stock.aggregate(total_quantity=Sum("quantity"))
        by_product = (
            in_stock.values("product_name")
            .annotate(pallets=Count("id"), quantity=Sum("quantity"))
            .order_by("-pallets", "product_name")
        )
        # Occupancy per row (1-5) helps spot unbalanced use of the floor.
        by_row = []
        for row in range(1, 6):
            storage = Location.objects.filter(row=row, is_transfer_point=False).count()
            occupied = in_stock.filter(location__row=row).count()
            by_row.append({"row": row, "occupied": occupied, "capacity": storage})

        oldest = in_stock.order_by("loaded_at").first()
        return Response(
            {
                "current": {
                    **current,
                    "occupancy_percent": round(100 * current["occupied"] / current["capacity"], 1)
                    if current["capacity"]
                    else 0,
                    "total_quantity": totals["total_quantity"] or 0,
                    "distinct_products": by_product.count(),
                    "oldest_pallet": PalletSerializer(oldest).data if oldest else None,
                },
                "history": services.daily_occupancy(7),
                "history_definition": (
                    "Each day's value is the number of occupied storage locations at the end "
                    "of that day (23:59:59, warehouse time zone). Today's value is as of now "
                    "and matches the live map. Values are computed from pallet load/unload "
                    "timestamps, the same records that drive the current map."
                ),
                "by_product": list(by_product),
                "by_row": by_row,
                "pallets": PalletSerializer(in_stock.order_by("location__row", "location__column"), many=True).data,
                "recent_movements": MovementSerializer(
                    StockMovement.objects.select_related(
                        "pallet", "from_location", "to_location", "performed_by"
                    )[:15],
                    many=True,
                ).data,
            }
        )
