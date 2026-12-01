"""Consistent JSON error shape for the API.

Every error response has at least {"detail": str}. Validation errors also
carry {"errors": {field: [messages]}} and business-rule conflicts carry a
machine-readable {"code": str} so the UI (and tests) can react precisely.
"""
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler


class WarehouseConflict(APIException):
    """A request that is valid in shape but conflicts with current state."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "The warehouse state changed; refresh and try again."
    default_code = "conflict"

    def __init__(self, detail: str, code: str):
        super().__init__(detail=detail, code=code)
        self.error_code = code


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, ValidationError):
        errors = response.data if isinstance(response.data, dict) else {"non_field_errors": response.data}
        first = next(iter(errors.values()), ["Invalid input."])
        message = first[0] if isinstance(first, list) and first else str(first)
        response.data = {"detail": str(message), "code": "validation_error", "errors": errors}
    elif isinstance(exc, WarehouseConflict):
        response.data = {"detail": str(exc.detail), "code": exc.error_code}
    elif isinstance(response.data, dict) and "detail" in response.data:
        response.data = {
            "detail": str(response.data["detail"]),
            "code": getattr(response.data["detail"], "code", "error"),
        }
    return response
