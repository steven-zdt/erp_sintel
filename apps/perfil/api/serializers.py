"""Serializers de la app perfil."""

from rest_framework import serializers

from apps.perfil.api.permissions import get_available_actions, get_permissions_context
from apps.perfil.models import Departamento, Perfil
from apps.usuarios.models import Rol


class PerfilSerializer(serializers.ModelSerializer):
    """Contrato del perfil consumido por el workspace (antes TenantProfileSerializer)."""

    user_id = serializers.IntegerField(source="user.id", read_only=True)
    user_email = serializers.EmailField(source="user.email", read_only=True)
    user_username = serializers.CharField(source="user.username", read_only=True)
    user_first_name = serializers.CharField(source="user.first_name", read_only=True)
    user_last_name = serializers.CharField(source="user.last_name", read_only=True)
    user_full_name = serializers.SerializerMethodField()
    rol = serializers.CharField(read_only=True)
    user_is_active = serializers.BooleanField(source="user.is_active", read_only=True)
    avatar_url = serializers.SerializerMethodField()
    available_actions = serializers.SerializerMethodField()
    permissions_context = serializers.SerializerMethodField()
    departamento_uuid = serializers.SlugRelatedField(
        queryset=Departamento.objects.all(),
        slug_field="uuid",
        source="departamento",
        required=False,
        allow_null=True,
    )
    departamento_nombre = serializers.CharField(source="departamento.nombre", read_only=True)

    class Meta:
        model = Perfil
        fields = [
            "id",
            "uuid",
            "user_id",
            "user_email",
            "user_username",
            "user_first_name",
            "user_last_name",
            "user_full_name",
            "user_is_active",
            "cargo",
            "departamento_uuid",
            "departamento_nombre",
            "telefono_corporativo",
            "avatar",
            "avatar_url",
            "configuracion",
            "rol",
            "available_actions",
            "permissions_context",
            "created_at",
            "updated_at",
        ]
        # rol solo se modifica via el endpoint assign-rol.
        read_only_fields = ["id", "uuid", "created_at", "updated_at"]
        extra_kwargs = {
            "avatar": {"required": False, "allow_null": True},
            "configuracion": {"required": False, "allow_null": True},
        }

    def get_user_full_name(self, obj) -> str:
        return " ".join(filter(None, [obj.user.first_name, obj.user.last_name])) or obj.user.email

    def get_avatar_url(self, obj) -> str | None:
        if not obj.avatar:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(obj.avatar.url) if request else obj.avatar.url

    def _requester(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def get_available_actions(self, obj) -> list[str]:
        return get_available_actions(self._requester())

    def get_permissions_context(self, obj) -> dict:
        return get_permissions_context(self._requester())

    def validate_configuracion(self, value):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("La configuracion debe ser un objeto JSON valido.")
        return value


class PerfilRolSerializer(serializers.Serializer):
    rol = serializers.ChoiceField(choices=Rol.choices)


class DepartamentoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Departamento
        fields = ["uuid", "nombre", "descripcion", "activo", "created_at", "updated_at"]
        read_only_fields = ["uuid", "created_at", "updated_at"]
        extra_kwargs = {"nombre": {"validators": []}}


class PerfilActivoSerializer(serializers.Serializer):
    activo = serializers.BooleanField()
