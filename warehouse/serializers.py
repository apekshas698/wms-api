import re

from rest_framework import serializers

from .models import TRANSFER_POINT, Pallet, Shuttle, StockMovement

LOCATION_RE = re.compile(r"^[A-E][1-5]$")


def _username(user):
    return user.username if user else None


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location.code", default=None)
    last_location = serializers.CharField(source="last_location.code")
    loaded_by = serializers.SerializerMethodField()
    unloaded_by = serializers.SerializerMethodField()

    class Meta:
        model = Pallet
        fields = [
            "id",
            "pallet_number",
            "barcode",
            "product_name",
            "quantity",
            "status",
            "location",
            "last_location",
            "loaded_at",
            "loaded_by",
            "unloaded_at",
            "unloaded_by",
        ]

    def get_loaded_by(self, obj):
        return _username(obj.loaded_by)

    def get_unloaded_by(self, obj):
        return _username(obj.unloaded_by)


class MovementSerializer(serializers.ModelSerializer):
    pallet_number = serializers.CharField(source="pallet.pallet_number")
    product_name = serializers.CharField(source="pallet.product_name")
    from_location = serializers.CharField(source="from_location.code")
    to_location = serializers.CharField(source="to_location.code")
    performed_by = serializers.SerializerMethodField()

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "movement_type",
            "pallet_number",
            "product_name",
            "from_location",
            "to_location",
            "performed_by",
            "created_at",
        ]

    def get_performed_by(self, obj):
        return _username(obj.performed_by)


class ShuttleSerializer(serializers.ModelSerializer):
    last_location = serializers.CharField(source="last_location.code", default=None)

    class Meta:
        model = Shuttle
        fields = [
            "identifier",
            "status",
            "battery_percent",
            "last_location",
            "last_operation_at",
            "updated_at",
        ]


def _normalise_location(value: str) -> str:
    code = value.strip().upper()
    if not LOCATION_RE.match(code):
        raise serializers.ValidationError("Use a location from A1 to E5, e.g. B3.")
    if code == TRANSFER_POINT:
        raise serializers.ValidationError("A1 is the transfer point; choose a storage location.")
    return code


class LoadSerializer(serializers.Serializer):
    """Input for a load operation. Text fields are trimmed; identifiers are
    upper-cased so 'plt-1' and 'PLT-1' count as the same pallet."""

    pallet_number = serializers.RegexField(
        r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$",
        error_messages={"invalid": "Use 1-32 letters, digits, '-' or '_' (no spaces)."},
    )
    barcode = serializers.RegexField(
        r"^[A-Za-z0-9-]{4,64}$",
        error_messages={"invalid": "Use 4-64 letters, digits or '-' (no spaces)."},
    )
    product_name = serializers.CharField(min_length=1, max_length=120)
    quantity = serializers.IntegerField(min_value=1, max_value=100000)
    location = serializers.CharField()

    def validate_pallet_number(self, value):
        return value.strip().upper()

    def validate_barcode(self, value):
        return value.strip().upper()

    def validate_product_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Product name is required.")
        return value

    def validate_location(self, value):
        return _normalise_location(value)


class UnloadSerializer(serializers.Serializer):
    location = serializers.CharField()
    pallet_id = serializers.IntegerField(required=False, min_value=1)

    def validate_location(self, value):
        return _normalise_location(value)
