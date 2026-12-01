from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Profile, Role, role_of
from .permissions import IsAdmin, IsAnyRole
from .serializers import (
    LoginSerializer,
    SetPasswordSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(
            request,
            username=serializer.validated_data["username"],
            password=serializer.validated_data["password"],
        )
        # authenticate() already returns None for inactive users.
        if user is None or role_of(user) is None:
            return Response(
                {"detail": "Invalid username or password."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        token, _ = Token.objects.get_or_create(user=user)
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        return Response({"token": token.key, "user": UserSerializer(user).data})


class LogoutView(APIView):
    permission_classes = [IsAnyRole]

    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAnyRole]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class UserListCreateView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        users = User.objects.select_related("profile").order_by("username")
        return Response(UserSerializer(users, many=True).data)

    @transaction.atomic
    def post(self, request):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = User.objects.create_user(username=data["username"], password=data["password"])
        Profile.objects.create(user=user, role=data["role"])
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


def _get_managed_user(request, pk) -> User:
    """Admins manage auditor/technician accounts only - never themselves or
    other admins. This prevents an admin locking everyone out."""
    user = get_object_or_404(User.objects.select_related("profile"), pk=pk)
    if user.pk == request.user.pk:
        raise PermissionDenied("You cannot change your own account here.")
    if role_of(user) == Role.ADMIN:
        raise PermissionDenied("Admin accounts cannot be changed through the API.")
    return user


class _ManagedUserView(APIView):
    permission_classes = [IsAdmin]


class UserDetailView(_ManagedUserView):
    def get(self, request, pk):
        return Response(UserSerializer(get_object_or_404(User, pk=pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        user = _get_managed_user(request, pk)
        serializer = UserUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if "role" in data:
            Profile.objects.update_or_create(user=user, defaults={"role": data["role"]})
        if "is_active" in data:
            user.is_active = data["is_active"]
            user.save(update_fields=["is_active"])
            if not user.is_active:
                # Removing access must take effect immediately, not at token expiry.
                Token.objects.filter(user=user).delete()
        user.refresh_from_db()
        return Response(UserSerializer(user).data)


class UserSetPasswordView(_ManagedUserView):
    @transaction.atomic
    def post(self, request, pk):
        user = _get_managed_user(request, pk)
        serializer = SetPasswordSerializer(data=request.data, context={"user": user})
        serializer.is_valid(raise_exception=True)
        user.set_password(serializer.validated_data["password"])
        user.save(update_fields=["password"])
        # Existing sessions of that user must log in again with the new password.
        Token.objects.filter(user=user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
