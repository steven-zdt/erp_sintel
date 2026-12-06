"""
CRUD Service para Empleados - Persistencia transaccional pura.

WARNING: SINTEL v2.61.4: Arquitectura Service Layer Modular.
- Este archivo contiene SOLO operaciones de persistencia (Create, Read, Update, Delete).
- Sin logica de negocio, solo acceso a datos con @transaction.atomic.
- Todas las funciones son @staticmethod.
"""

import logging
from decimal import Decimal

from django.db import transaction

from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina
from apps.empleados.services.plantilla_service import asignar_plantilla_a_contrato

logger = logging.getLogger(__name__)


class EmpleadoCRUDService:
    """Operaciones CRUD puras para Empleado."""

    @staticmethod
    @transaction.atomic
    def crear_empleado(data: dict) -> Empleado:
        """Crea un nuevo empleado."""
        empleado = Empleado.objects.create(**data)
        logger.info(f"[EmpleadoCRUD] Creado empleado ID={empleado.id}")
        return empleado

    @staticmethod
    @transaction.atomic
    def actualizar_empleado(empleado: Empleado, data: dict) -> Empleado:
        """Actualiza un empleado existente."""
        for key, value in data.items():
            setattr(empleado, key, value)
        empleado.save()
        logger.info(f"[EmpleadoCRUD] Actualizado empleado ID={empleado.id}")
        return empleado

    @staticmethod
    @transaction.atomic
    def eliminar_empleado(empleado: Empleado) -> dict:
        """Elimina un empleado y retorna conteo de dependencias eliminadas."""
        empleado_id = empleado.id

        devengos_qs = Devengo.objects.filter(
            empleado_id=empleado_id,
        ).only("id")
        contratos_qs = Contrato.objects.filter(
            empleado_id=empleado_id,
        ).only("id")

        # Contar dependencias antes de eliminar
        contratos_count = contratos_qs.count()
        devengos_count = devengos_qs.count()

        # Eliminar dependencias
        if devengos_count > 0:
            devengos_qs.delete()
        if contratos_count > 0:
            contratos_qs.delete()

        # Desvincular tareas cortas de proyectos (FK nullable, PROTECT)
        from django.apps import apps as django_apps

        TareaCorta = django_apps.get_model("proyectos", "TareaCorta")
        TareaCorta.objects.filter(empleado_id=empleado_id).update(empleado=None)

        empleado.delete()

        logger.info(
            f"[EmpleadoCRUD] Eliminado empleado ID={empleado_id}. "
            f"Contratos: {contratos_count}, Devengos: {devengos_count}"
        )

        return {
            "contratos_eliminados": contratos_count,
            "devengos_eliminados": devengos_count,
            "empleado_eliminado": True,
        }


class ContratoCRUDService:
    """Operaciones CRUD puras para Contrato."""

    @staticmethod
    @transaction.atomic
    def crear_contrato(empleado: Empleado, data: dict) -> Contrato:
        """Crea un nuevo contrato."""
        # Sincronizar campos legacy y nuevos
        if "estado" in data:
            data["activo"] = data["estado"] == "ACTIVO"
        if "estado" not in data:
            data["estado"] = "ACTIVO"
        if "activo" not in data:
            data["activo"] = True

        plantilla_uuid = data.pop("plantilla_uuid", None)
        contrato = Contrato(empleado=empleado, **data)
        # La plantilla del tipo de contrato (o la elegida) con una copia de sus reglas.
        asignar_plantilla_a_contrato(contrato, plantilla_uuid)
        contrato.save()
        logger.info(f"[ContratoCRUD] Creado contrato ID={contrato.id} para empleado {empleado.id}")
        return contrato

    @staticmethod
    @transaction.atomic
    def actualizar_contrato(contrato: Contrato, data: dict) -> Contrato:
        """Actualiza un contrato existente."""
        # Sincronizar campos legacy y nuevos
        if "estado" in data:
            data["activo"] = data["estado"] == "ACTIVO"

        plantilla_uuid = data.pop("plantilla_uuid", None)
        tipo_anterior = contrato.tipo
        for key, value in data.items():
            setattr(contrato, key, value)
        # Elegir otra plantilla, o cambiar de tipo, vuelve a tomar la plantilla y su copia.
        if plantilla_uuid or contrato.tipo != tipo_anterior:
            asignar_plantilla_a_contrato(contrato, plantilla_uuid)
        contrato.save()
        logger.info(f"[ContratoCRUD] Actualizado contrato ID={contrato.id}")
        return contrato

    @staticmethod
    @transaction.atomic
    def desactivar_contratos_previos(empleado: Empleado, contrato_excluir=None):
        """Desactiva contratos previos activos de un empleado."""
        qs_previos = Contrato.objects.filter(empleado=empleado, estado="ACTIVO")

        if contrato_excluir:
            qs_previos = qs_previos.exclude(pk=contrato_excluir.pk)

        count = qs_previos.update(activo=False, estado="INACTIVO")
        logger.info(
            f"[ContratoCRUD] Desactivados {count} contratos previos del empleado {empleado.id}"
        )
        return count


class DevengoCRUDService:
    """Operaciones CRUD puras para Devengo (Nomina)."""

    @staticmethod
    @transaction.atomic
    def crear_devengo(empleado: Empleado, data: dict) -> Devengo:
        """Crea un nuevo registro de nomina."""
        devengo = Devengo.objects.create(empleado=empleado, **data, anulado=False)
        logger.info(f"[DevengoCRUD] Creado devengo ID={devengo.id} para empleado {empleado.id}")
        return devengo

    @staticmethod
    @transaction.atomic
    def actualizar_devengo(devengo: Devengo, data: dict) -> Devengo:
        """Actualiza un registro de nomina existente."""
        for key, value in data.items():
            setattr(devengo, key, value)
        devengo.save()
        logger.info(f"[DevengoCRUD] Actualizado devengo ID={devengo.id}")
        return devengo

    @staticmethod
    @transaction.atomic
    def anular_devengo(devengo: Devengo) -> Devengo:
        """Marca un devengo como anulado (inmutabilidad contable)."""
        if devengo.anulado:
            raise ValueError("El desprendible ya esta anulado.")

        DevengoCRUDService.ajustar_prestamo(devengo, Decimal("0"))
        # Una nomina anulada ya no paga sus liquidaciones: quedan libres (y proyectadas) para otra nomina.
        devengo.liquidaciones.update(devengo=None, estado="PROYECTADO")
        devengo.anulado = True
        devengo.save(update_fields=["anulado"])
        logger.info(f"[DevengoCRUD] Anulado devengo ID={devengo.id}")
        return devengo

    @staticmethod
    @transaction.atomic
    def actualizar_estado_pago(devengo: Devengo, estado_pago: str, **campos_auditoria) -> Devengo:
        """DEUDA-31: persiste la transicion de aprobacion/pago INDIVIDUAL de
        este Devengo + los campos de auditoria que la acompanan
        (aprobado_por/fecha_aprobacion, pagado_por/fecha_pago_real). Mismo
        patron que PeriodoNominaCRUDService.actualizar_estado() -- no valida
        que la transicion sea legal, esa responsabilidad es de
        DevengoBusinessService. No es lo mismo que anular_devengo(): esto
        no toca el campo `anulado` ni la inmutabilidad contable del calculo."""
        devengo.estado_pago = estado_pago
        update_fields = ["estado_pago", "updated_at"]
        for campo, valor in campos_auditoria.items():
            setattr(devengo, campo, valor)
            update_fields.append(campo)
        devengo.save(update_fields=update_fields)
        if estado_pago == "PAGADO":  # sus liquidaciones enlazadas se pagan con ella
            from apps.empleados.services.prima_nomina_service import LiquidacionNominaService

            LiquidacionNominaService.pagar_enlazadas([devengo])
        logger.info(f"[DevengoCRUD] Devengo ID={devengo.id} -> estado_pago={estado_pago}")
        return devengo

    @staticmethod
    @transaction.atomic
    def eliminar_devengo(devengo: Devengo) -> int:
        """Elimina un devengo y retorna su ID."""
        DevengoCRUDService.ajustar_prestamo(devengo, Decimal("0"))
        devengo.liquidaciones.update(devengo=None, estado="PROYECTADO")
        devengo_id = devengo.id
        devengo.delete()
        logger.info(f"[DevengoCRUD] Eliminado devengo ID={devengo_id}")
        return devengo_id

    @staticmethod
    @transaction.atomic
    def ajustar_prestamo(devengo: Devengo, cuota: Decimal) -> Decimal:
        """Deja restada del saldo de prestamo del contrato la `cuota` de esta nomina (0 la devuelve).

        `prestamo_abonado` guarda lo realmente restado (nunca mas que el saldo): devolverlo es exacto y una
        nomina que no resto nada (las anteriores a este campo) no infla el saldo. Devuelve lo que queda
        restado; si es menor que `cuota`, el saldo no alcanzaba.
        """
        previo = (
            Devengo.objects.select_for_update()
            .values_list("prestamo_abonado", flat=True)
            .get(pk=devengo.pk)
        )
        contrato = Contrato.objects.select_for_update().get(pk=devengo.contrato_id)
        disponible = contrato.prestamos_empresa + previo
        abonado = min(max(Decimal(str(cuota or 0)), Decimal("0")), disponible)
        if abonado == previo:
            return abonado
        contrato.prestamos_empresa = disponible - abonado
        contrato.save(update_fields=["prestamos_empresa", "updated_at"])
        devengo.prestamo_abonado = abonado
        devengo.save(update_fields=["prestamo_abonado", "updated_at"])
        logger.info(
            "[DevengoCRUD] Prestamo del contrato %s: nomina %s resta %s (antes %s), saldo %s",
            contrato.pk,
            devengo.pk,
            abonado,
            previo,
            contrato.prestamos_empresa,
        )
        return abonado


class PeriodoNominaCRUDService:
    """Operaciones CRUD puras para PeriodoNomina. Sin logica de negocio ni
    validaciones de maquina de estados -- eso vive en business_service.py."""

    @staticmethod
    @transaction.atomic
    def crear_periodo(data: dict, creado_por=None) -> PeriodoNomina:
        """Crea un periodo de nomina en estado ABIERTO (default del modelo)."""
        periodo = PeriodoNomina.objects.create(creado_por=creado_por, **data)
        logger.info(f"[PeriodoNominaCRUD] Creado periodo ID={periodo.id} ({periodo.periodo_mes})")
        return periodo

    @staticmethod
    @transaction.atomic
    def actualizar_estado(periodo: PeriodoNomina, estado: str, **campos_auditoria) -> PeriodoNomina:
        """Persiste una transicion de estado + los campos de auditoria que la
        acompanan (aprobado_por/fecha_aprobacion, pagado_por/fecha_pago_real, etc.).
        No valida que la transicion sea legal -- esa responsabilidad es de
        PeriodoNominaBusinessService."""
        periodo.estado = estado
        update_fields = ["estado", "updated_at"]
        for campo, valor in campos_auditoria.items():
            setattr(periodo, campo, valor)
            update_fields.append(campo)
        periodo.save(update_fields=update_fields)
        if estado == "PAGADO":  # las liquidaciones que van en sus nominas se pagan con el periodo
            from apps.empleados.services.prima_nomina_service import LiquidacionNominaService

            LiquidacionNominaService.pagar_enlazadas(periodo.devengos.filter(anulado=False))
        logger.info(f"[PeriodoNominaCRUD] Periodo ID={periodo.id} -> estado={estado}")
        return periodo
