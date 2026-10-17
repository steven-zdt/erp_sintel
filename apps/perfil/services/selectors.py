from django.db.models import Q

from apps.perfil.models import Departamento, Perfil

DEPARTAMENTO_LIST_FIELDS = (
    "id",
    "uuid",
    "nombre",
    "descripcion",
    "activo",
    "created_at",
    "updated_at",
)

LIST_FIELDS = (
    "id",
    "uuid",
    "user__id",
    "user__email",
    "user__username",
    "user__first_name",
    "user__last_name",
    "user__rol",
    "user__is_superuser",
    "cargo",
    "departamento__id",
    "departamento__uuid",
    "departamento__nombre",
    "telefono_corporativo",
    "avatar",
    "configuracion",
    "created_at",
    "updated_at",
)

DETAIL_FIELDS = LIST_FIELDS


class DepartamentoSelector:
    @staticmethod
    def get_list(search=None):
        qs = Departamento.objects.only(*DEPARTAMENTO_LIST_FIELDS)
        if search:
            qs = qs.filter(Q(nombre__icontains=search) | Q(descripcion__icontains=search))
        return qs

    @staticmethod
    def get_detail(uuid):
        return Departamento.objects.filter(uuid=uuid).only(*DEPARTAMENTO_LIST_FIELDS).first()


class PerfilSelector:
    @staticmethod
    def _base():
        return Perfil.objects.select_related("user", "departamento").only(*LIST_FIELDS)

    @staticmethod
    def get_list(search=None):
        qs = PerfilSelector._base().order_by("-created_at")
        if search:
            qs = qs.filter(
                Q(user__email__icontains=search)
                | Q(user__username__icontains=search)
                | Q(user__first_name__icontains=search)
                | Q(user__last_name__icontains=search)
                | Q(cargo__icontains=search)
                | Q(departamento__nombre__icontains=search)
            )
        return qs

    @staticmethod
    def get_detail(uuid):
        return PerfilSelector._base().filter(uuid=uuid).first()

    @staticmethod
    def get_by_user(user_id):
        return PerfilSelector._base().filter(user_id=user_id).first()
