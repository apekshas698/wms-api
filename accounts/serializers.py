from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import Role, role_of

# Admins can hand out these roles through the API. New admin accounts are
# created only by the seed command or `createsuperuser` (see DESIGN.md).
ASSIGNABLE_ROLES = (Role.AUDITOR, Role.TECHNICIAN)


class UserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "role", "is_active", "date_joined", "last_login"]

    def get_role(self, obj):
        return role_of(obj)


def _validate_password(password: str, user=None) -> str:
    if any(ch.isspace() for ch in password):
        raise serializers.ValidationError("Password must not contain whitespace.")
    if len(password) > 128:
        raise serializers.ValidationError("Password must be at most 128 characters.")
    try:
        password_validation.validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError(list(exc.messages))
    return password


class UserCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(
        r"^[A-Za-z0-9_.@+-]{3,150}$",
        error_messages={"invalid": "Use 3-150 letters, digits or _ . @ + -"},
    )
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    role = serializers.ChoiceField(choices=[(r.value, r.label) for r in ASSIGNABLE_ROLES])

    def validate_username(self, value):
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("A user with this username already exists.")
        return value

    def validate(self, attrs):
        try:
            _validate_password(attrs["password"], User(username=attrs["username"]))
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({"password": exc.detail})
        return attrs


class UserUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(
        choices=[(r.value, r.label) for r in ASSIGNABLE_ROLES], required=False
    )
    is_active = serializers.BooleanField(required=False)


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_password(self, value):
        return _validate_password(value, self.context.get("user"))


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(trim_whitespace=False)
