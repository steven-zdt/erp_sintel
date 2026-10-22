from django.db import transaction

from apps.perfil.models import Departamento, Perfil


class DepartamentoCRUDService:
    MUTABLE_FIELDS = frozenset({"nombre", "descripcion", "activo"})

    @staticmethod
    def create_departamento(nombre, descripcion="", activo=True):
        return Departamento.objects.create(
            nombre=nombre.strip(),
            descripcion=descripcion.strip() if descripcion else "",
            activo=activo,
        )

    @staticmethod
    def update_departamento(departamento, validated_data):
        update_fields = []
        for attr, value in validated_data.items():
            if attr not in DepartamentoCRUDService.MUTABLE_FIELDS:
                continue
            setattr(departamento, attr, value.strip() if isinstance(value, str) else value)
            update_fields.append(attr)
        if update_fields:
            departamento.save(update_fields=[*update_fields, "updated_at"])
        return departamento

    @staticmethod
    def delete_departamento(departamento):
        departamento.delete()
        return True


class PerfilCRUDService:
    # Allowlist: campos protegidos (user, uuid, id) se ignoran en silencio.
    MUTABLE_FIELDS = frozenset(
        {"cargo", "departamento", "telefono_corporativo", "avatar", "configuracion"}
    )

    @staticmethod
    def create_profile(user, defaults=None):
        profile, _ = Perfil.objects.get_or_create(user=user, defaults=defaults or {})
        return profile

    @staticmethod
    def perfil_de(user):
        """Perfil del usuario de un request (autor/solicitante de un documento), creandolo
        si falta: es perezoso y un cliente solo-API puede no tenerlo. None si es anonimo."""
        if user is None or not user.is_authenticated:
            return None
        return PerfilCRUDService.create_profile(user)

    @staticmethod
    def update_profile(profile, validated_data):
        update_fields = []
        for attr, value in validated_data.items():
            if attr not in PerfilCRUDService.MUTABLE_FIELDS:
                continue
            setattr(profile, attr, value)
            update_fields.append(attr)
        if update_fields:
            profile.save(update_fields=[*update_fields, "updated_at"])
        return profile

    @staticmethod
    @transaction.atomic
    def assign_rol(profile, new_rol: str):
        """El rol vive en User (decision D1)."""
        user = profile.user
        user.rol = new_rol
        user.save(update_fields=["rol"])
        return profile

    @staticmethod
    def delete_profile(profile):
        profile.delete()
        return True
