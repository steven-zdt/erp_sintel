"""
Reglas de negocio de Empresa, Sede y Area sobre las primitivas CRUD.

En crm_sintel cada metodo recibia `empresa_id` para el DSV anti-IDOR; en
single-tenant se conserva la validacion de existencia del objeto.
"""

from django.db import transaction

from apps.empresa.models import Area, Empresa, Sede

from .crud_service import (
    actualizar_area_db,
    actualizar_empresa_db,
    actualizar_sede_db,
    crear_area_db,
    crear_empresa_db,
    crear_sede_db,
    eliminar_area_db,
    eliminar_sede_db,
)


class EmpresaService:
    @staticmethod
    @transaction.atomic
    def get_or_create_empresa(data: dict) -> Empresa:
        empresa = Empresa.get_solo()
        if empresa:
            return empresa
        return crear_empresa_db(data)

    @staticmethod
    @transaction.atomic
    def update_empresa(data: dict) -> Empresa:
        empresa = Empresa.get_solo()
        if not empresa:
            raise Empresa.DoesNotExist("No existe empresa configurada.")
        return actualizar_empresa_db(empresa, data)

    @staticmethod
    @transaction.atomic
    def upsert_empresa(data: dict) -> tuple[Empresa, bool]:
        """Crea la empresa si no existe o la actualiza. Retorna (empresa, creada)."""
        empresa = Empresa.get_solo()
        if empresa:
            return actualizar_empresa_db(empresa, data), False
        return crear_empresa_db(data), True


@transaction.atomic
def asegurar_estructura_organizacional_inicial() -> Sede:
    """Garantiza una Sede "Principal" con al menos un Area "General". Idempotente."""
    sede = Sede.objects.order_by("nombre").first()
    if sede is None:
        sede = SedeService.crear_sede({"nombre": "Principal"})

    if not Area.objects.filter(sede=sede).exists():
        AreaService.crear_area(
            {"sede": sede.id, "nombre": "General", "codigo_funcionamiento": "GEN"}
        )
    return sede


def _get_sede(uuid_str) -> Sede:
    sede = Sede.objects.filter(uuid=uuid_str).first()
    if not sede:
        raise Sede.DoesNotExist("Sede no encontrada.")
    return sede


def _get_area(uuid_str) -> Area:
    area = Area.objects.filter(uuid=uuid_str).first()
    if not area:
        raise Area.DoesNotExist("Area no encontrada.")
    return area


class SedeService:
    @staticmethod
    @transaction.atomic
    def crear_sede(data: dict) -> Sede:
        return crear_sede_db(data)

    @staticmethod
    @transaction.atomic
    def actualizar_sede(uuid_str, data: dict) -> Sede:
        return actualizar_sede_db(_get_sede(uuid_str), data)

    @staticmethod
    @transaction.atomic
    def eliminar_sede(uuid_str) -> None:
        eliminar_sede_db(_get_sede(uuid_str))


class AreaService:
    @staticmethod
    @transaction.atomic
    def crear_area(data: dict) -> Area:
        return crear_area_db(data)

    @staticmethod
    @transaction.atomic
    def actualizar_area(uuid_str, data: dict) -> Area:
        return actualizar_area_db(_get_area(uuid_str), data)

    @staticmethod
    @transaction.atomic
    def eliminar_area(uuid_str) -> None:
        eliminar_area_db(_get_area(uuid_str))
