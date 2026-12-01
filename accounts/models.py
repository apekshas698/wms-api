from typing import Optional

from django.conf import settings
from django.db import models


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    AUDITOR = "auditor", "Auditor"
    TECHNICIAN = "technician", "Technician"


class Profile(models.Model):
    """Application role for a Django user (one role per user)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.AUDITOR)

    def __str__(self) -> str:
        return f"{self.user.username} ({self.role})"


def role_of(user) -> Optional[str]:
    """Return the user's role, or None for anonymous/role-less users.

    Django superusers without a profile are treated as admins so that
    `createsuperuser` produces a usable account.
    """
    if not user or not user.is_authenticated:
        return None
    profile = getattr(user, "profile", None)
    if profile is not None:
        return profile.role
    if user.is_superuser:
        return Role.ADMIN
    return None
