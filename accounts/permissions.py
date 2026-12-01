"""Role-based DRF permission classes.

Every protected view declares exactly which roles may call it; the UI hides
controls too, but these checks are the real enforcement.
"""
from rest_framework.permissions import BasePermission

from .models import Role, role_of


class HasRole(BasePermission):
    allowed_roles: tuple = ()
    message = "Your role does not allow this action."

    def has_permission(self, request, view) -> bool:
        return role_of(request.user) in self.allowed_roles


class IsAnyRole(HasRole):
    """Any logged-in, active user that has a role (view-only features)."""

    allowed_roles = (Role.ADMIN, Role.AUDITOR, Role.TECHNICIAN)


class IsAdmin(HasRole):
    allowed_roles = (Role.ADMIN,)
    message = "Only admins can manage users."


class IsAuditorOrAdmin(HasRole):
    allowed_roles = (Role.ADMIN, Role.AUDITOR)
    message = "Only auditors and admins can view the dashboard."


class IsTechnicianOrAdmin(HasRole):
    allowed_roles = (Role.ADMIN, Role.TECHNICIAN)
    message = "Only technicians and admins can load or unload pallets."
