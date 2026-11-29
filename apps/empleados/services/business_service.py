"""
Business Service para Empleados - Logica de negocio y orquestacion.

WARNING: SINTEL v2.61.4: Arquitectura Service Layer Modular.
- Este archivo contiene SOLO logica de negocio (validaciones, calculos, orquestacion).
- Delega persistencia a crud_service.py.
- Todas las funciones son @staticmethod.
"""

import logging
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.apps import apps as django_apps
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.formatting import formatear_cop
from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    LiquidacionPrestacion,
    PeriodoNomina,
)
from apps.empleados.services.crud_service import (
    ContratoCRUDService,
    DevengoCRUDService,
    EmpleadoCRUDService,
    PeriodoNominaCRUDService,
)
from apps.empleados.services.liquidacion_formal import (
    _NOMBRE_CONCEPTO as _NOMBRE_CONCEPTO_PARCIAL,
)
from apps.empleados.services.liquidacion_formal import (
    CONCEPTOS_POR_TIPO,
    LiquidacionFormalService,
)
from apps.empleados.services.plantilla_parametros import ParametrosNormativos
from apps.empleados.services.plantilla_service import parametros_activos, resolver, snapshot
from apps.empleados.services.selectors import ContratoSelector, EmpleadoSelector

logger = logging.getLogger(__name__)


def _iso(fecha) -> str | None:
    return fecha.strftime("%Y-%m-%d") if fecha else None


# ---------------------------------------------------------------------------
# Constantes monetarias — SSoT para toda la lógica de nómina
# ---------------------------------------------------------------------------
MONEY_Q = Decimal("0.01")  # Cuantizador COP: 2 decimales
_DIAS_MENSUALES = Decimal("30")  # Base comercial Colombia (mes = 30 días)
_HORAS_MENSUALES = Decimal("200")  # Ley 2101/2021: jornada mensual de referencia


def _cancelar_solicitudes_pendientes(objeto_uuid, motivo: str) -> None:
    """Cierra la solicitud del Centro de Aprobaciones de un devengo/periodo que deja de existir como
    documento vivo (anulado o eliminado): sin esto quedaba PENDIENTE y contada en el banner. Import local:
    approvals ya importa empleados (registry), nunca al reves a nivel de modulo."""
    from apps.approvals.services.business_service import ApprovalBusinessService

    ApprovalBusinessService.cancelar_pendientes_de_documento(objeto_uuid, motivo)


def _to_decimal(value, *, allow_negative: bool = False) -> Decimal:
    """
    Convierte cualquier valor numérico entrante a Decimal sin trampa de float.

    Regla de oro: SIEMPRE usar str(value) como puente para evitar
    la imprecisión binaria de float (ej. float(0.1) → 0.100000000000000005...).

    Args:
        value: int, float, str, Decimal o None.
        allow_negative: si False (default), aplica max(0, resultado).

    Returns:
        Decimal seguro, nunca lanza excepción.
    """
    try:
        if isinstance(value, Decimal):
            result = value
        else:
            result = Decimal(str(value)) if value is not None else Decimal("0.00")
    except Exception:
        result = Decimal("0.00")

    if not allow_negative:
        return max(Decimal("0.00"), result)
    return result


class EmpleadoBusinessService:
    """Logica de negocio para Empleado."""

    @staticmethod
    def crear_empleado(data: dict) -> Empleado:
        """Orquesta la creacion de un empleado con validaciones."""
        return EmpleadoCRUDService.crear_empleado(data)

    @staticmethod
    @transaction.atomic
    def actualizar_empleado(empleado: Empleado, data: dict) -> Empleado:
        """
        Orquesta la actualizacion de un empleado.

        WARNING [mision auditoria nomina FASE 22, 2026-09-10]: si `estado`
        transiciona ACTIVO->RETIRADO, delega SIEMPRE a retirar_empleado()
        -- ya no basta con cambiar el campo `estado` (esa era exactamente
        la brecha detectada: "no permitir que simplemente se cambie
        estado=RETIRADO sin ejecutar las validaciones correspondientes").
        Este es el unico punto de entrada tanto para el PATCH generico del
        ViewSet como para cualquier otro caller futuro.
        """
        nuevo_estado = data.get("estado", empleado.estado)
        estado_anterior = empleado.estado

        # El retiro ya genero contrato cerrado y liquidacion definitiva con esos datos:
        # no se reescribe fecha ni motivo de un empleado ya retirado.
        if estado_anterior == "RETIRADO":
            cambia_retiro = any(
                campo in data and data[campo] != getattr(empleado, campo)
                for campo in ("fecha_retiro", "motivo_retiro")
            )
            if cambia_retiro:
                raise ValidationError(
                    {"estado": "El empleado ya esta retirado; no se puede cambiar su retiro."}
                )

        if estado_anterior != "RETIRADO" and nuevo_estado == "RETIRADO":
            motivo_retiro = data.pop("motivo_retiro", None)
            fecha_retiro = data.pop("fecha_retiro", None)
            data.pop("estado", None)
            # Aplicar el resto de campos editados en el mismo request (ej.
            # telefono, email) antes de ejecutar el flujo de retiro.
            if data:
                empleado = EmpleadoCRUDService.actualizar_empleado(empleado, data)
            resultado = EmpleadoBusinessService.retirar_empleado(
                empleado=empleado,
                motivo_retiro=motivo_retiro,
                fecha_retiro=fecha_retiro,
            )
            empleado_final = resultado["empleado"]
            # PLAN_REDISENO_UX_NOMINA (F3, asistente de retiro): retirar_
            # empleado() calcula indemnizacion/liquidacion pero este metodo
            # solo puede devolver el Empleado (contrato de retorno usado por
            # el resto de actualizar_empleado()). Se adjunta como atributo
            # transitorio (no persistido) para que el ViewSet lo lea y lo
            # incluya en la respuesta HTTP -- sin esto el PATCH generico
            # "pierde" si se genero liquidacion o no, y el usuario no se
            # entera salvo que vaya a buscarla manualmente a otra pestaña.
            indemnizacion = resultado["indemnizacion"]
            liquidacion = resultado["liquidacion"]
            empleado_final._retiro_resultado = {
                "contrato_cancelado": resultado["contrato_cancelado"],
                "indemnizacion": (
                    {k: (str(v) if isinstance(v, Decimal) else v) for k, v in indemnizacion.items()}
                    if indemnizacion
                    else None
                ),
                "liquidacion": (
                    {
                        "uuid": str(liquidacion.uuid),
                        "valor_total": str(liquidacion.valor_total),
                        "estado": liquidacion.estado,
                    }
                    if liquidacion
                    else None
                ),
            }
            return empleado_final

        return EmpleadoCRUDService.actualizar_empleado(empleado, data)

    @staticmethod
    @transaction.atomic
    def retirar_empleado(
        empleado: Empleado,
        motivo_retiro: str,
        fecha_retiro,
        dias_salario_pendiente: int = 0,
    ) -> dict:
        """
        Flujo controlado de retiro (mision auditoria nomina FASE 21/22,
        2026-09-10): Empleado ACTIVO -> registrar retiro (fecha + motivo) ->
        cerrar contrato -> calcular indemnizacion si aplica -> generar
        liquidacion definitiva -> Empleado RETIRADO.

        Reutiliza NominaCalculationService.calcular_liquidacion_prestaciones()
        (motor ya probado, sin duplicar formulas) para prima/cesantias/
        intereses/vacaciones/salario pendiente; solo la indemnizacion es
        nueva (calcular_indemnizacion_despido()).

        SUPUESTO DOCUMENTADO: si el empleado no tiene contrato activo o no
        tiene ningun Devengo registrado, el retiro procede igual (el
        empleado queda RETIRADO) pero NO se genera LiquidacionPrestacion
        automatica -- no hay base de calculo real que liquidar. Se reporta
        en el resultado ('liquidacion': None), no se falla silenciosamente.
        """

        if empleado.estado == "RETIRADO":
            raise ValidationError({"estado": "El empleado ya esta retirado."})

        motivos_validos = {c[0] for c in Empleado._meta.get_field("motivo_retiro").choices}
        if not motivo_retiro or motivo_retiro not in motivos_validos:
            raise ValidationError(
                {
                    "motivo_retiro": f"Motivo de retiro requerido. Valores validos: {sorted(motivos_validos)}."
                }
            )

        if not fecha_retiro:
            raise ValidationError(
                {"fecha_retiro": "La fecha de retiro es requerida para retirar un empleado."}
            )
        if isinstance(fecha_retiro, str):
            from django.utils.dateparse import parse_date

            parsed = parse_date(fecha_retiro)
            if not parsed:
                raise ValidationError({"fecha_retiro": "Formato de fecha invalido."})
            fecha_retiro = parsed
        if fecha_retiro < empleado.fecha_ingreso:
            raise ValidationError(
                {"fecha_retiro": "La fecha de retiro no puede ser anterior a la fecha de ingreso."}
            )

        # G5-01: no se retira con una fecha anterior a nominas que ya tienen fecha de pago
        # posterior (quedarian pagos a un retirado). Hay que anularlas o elegir otra fecha.
        posteriores = list(
            Devengo.objects.filter(
                empleado=empleado, anulado=False, fecha_pago__gt=fecha_retiro
            ).order_by("fecha_pago")[:5]
        )
        if posteriores:
            fechas = ", ".join(
                f"{d.periodo_mes} (pago {d.fecha_pago:%d/%m/%Y})" for d in posteriores
            )
            raise ValidationError(
                {
                    "fecha_retiro": (
                        f"El colaborador tiene nominas con fecha de pago posterior al retiro: "
                        f"{fechas}. Anulelas o elija una fecha de retiro igual o posterior."
                    )
                }
            )

        contrato = ContratoSelector.get_activo_for_empleado(empleado.id)

        indemnizacion_info = None
        if contrato:
            indemnizacion_info = NominaCalculationService.calcular_indemnizacion_despido(
                contrato=contrato,
                fecha_retiro=fecha_retiro,
                motivo_retiro=motivo_retiro,
            )

        empleado = EmpleadoCRUDService.actualizar_empleado(
            empleado,
            {
                "estado": "RETIRADO",
                "fecha_retiro": fecha_retiro,
                "motivo_retiro": motivo_retiro,
            },
        )

        contrato_cancelado = False
        if contrato:
            Contrato.objects.filter(pk=contrato.pk).update(
                estado="INACTIVO",
                activo=False,
                fecha_fin=fecha_retiro,
            )
            contrato_cancelado = True
            logger.info(
                f"[EmpleadoBusiness] Empleado {empleado.id} retirado (motivo={motivo_retiro}, "
                f"fecha={fecha_retiro}). Contrato {contrato.id} cerrado con fecha_fin={fecha_retiro}."
            )
        else:
            logger.info(
                f"[EmpleadoBusiness] Empleado {empleado.id} retirado (motivo={motivo_retiro}) sin contrato activo."
            )

        liquidacion = None
        if contrato:
            try:
                valor_indemnizacion = (
                    indemnizacion_info["valor"] if indemnizacion_info else Decimal("0.00")
                )
                resultado_calc = NominaCalculationService.calcular_liquidacion_prestaciones(
                    contrato=contrato,
                    tipo_liquidacion="LIQUIDACION_DEFINITIVA",
                    fecha_corte=fecha_retiro,
                    dias_salario_pendiente=dias_salario_pendiente,
                    indemnizacion=valor_indemnizacion,
                )
                # JSONField sin encoder Decimal-safe (igual que el patron ya
                # usado en LiquidacionPrestacionViewSet.create()) -- stringificar
                # todo Decimal antes de guardar o falla con TypeError en save().
                formal = resultado_calc.pop("formal", None)  # un contrato PRESTACION no liquida
                desglose = {
                    k: (str(v) if isinstance(v, Decimal) else v) for k, v in resultado_calc.items()
                }
                desglose["indemnizacion_detalle"] = {
                    k: (str(v) if isinstance(v, Decimal) else v)
                    for k, v in (indemnizacion_info or {}).items()
                }
                liquidacion = LiquidacionPrestacion.objects.create(
                    empleado=empleado,
                    contrato=contrato,
                    tipo_liquidacion="LIQUIDACION_DEFINITIVA",
                    fecha_corte=fecha_retiro,
                    dias_base_calculo=resultado_calc["dias_cesantias"],
                    base_salarial=Decimal(str(contrato.salario_mensual))
                    + Decimal(str(contrato.auxilio_transporte)),
                    valor_total=resultado_calc["total_neto"],
                    estado="PROYECTADO",
                    desglose_conceptos=desglose,
                    observaciones=f"Generada automaticamente por retiro (motivo: {motivo_retiro}).",
                    **(
                        LiquidacionFormalService.campos_modelo(
                            formal,
                            causa=str(motivo_retiro or "").replace("_", " ").capitalize(),
                            cargo=contrato.cargo or "",
                        )
                        if formal
                        else {}
                    ),
                )
            except ValidationError as exc:
                logger.warning(
                    f"[EmpleadoBusiness] No se genero liquidacion definitiva automatica para "
                    f"empleado {empleado.id}: {exc}"
                )

        return {
            "empleado": empleado,
            "contrato_cancelado": contrato_cancelado,
            "indemnizacion": indemnizacion_info,
            "liquidacion": liquidacion,
        }

    @staticmethod
    def eliminar_empleado_retirado(empleado: Empleado) -> dict:
        """
        Elimina un empleado RETIRADO y sus dependencias en cascada.
        Condiciones de bloqueo: estado != RETIRADO, contrato activo, nomina activa,
        tareas asignadas en proyectos.
        """
        if empleado.estado != "RETIRADO":
            raise ValidationError(
                f"Solo se pueden eliminar empleados con estado RETIRADO. "
                f"Estado actual: {empleado.estado}."
            )
        if (
            Contrato.objects.filter(empleado=empleado, estado="ACTIVO").exists()
            or Contrato.objects.filter(empleado=empleado, activo=True).exists()
        ):
            raise ValidationError(
                "No se puede eliminar el empleado porque tiene un contrato activo. "
                "Finalice o cancele el contrato primero."
            )
        if Devengo.objects.filter(empleado=empleado, anulado=False).exists():
            raise ValidationError(
                "No se puede eliminar el empleado porque tiene nominas activas. "
                "Anule las nominas antes de eliminar."
            )

        if LiquidacionPrestacion.objects.filter(empleado=empleado).exists():
            raise ValidationError(
                "No se puede eliminar el empleado porque tiene liquidaciones de prestaciones "
                "registradas (soporte del retiro). Elimine las liquidaciones primero."
            )

        if (
            django_apps.get_model("proyectos", "TareaCorta")
            .objects.filter(empleado=empleado)
            .exists()
        ):
            raise ValidationError(
                "No se puede eliminar el empleado porque tiene tareas asignadas en proyectos. "
                "Desvincule las tareas primero."
            )
        return EmpleadoCRUDService.eliminar_empleado(empleado)

    @staticmethod
    @transaction.atomic
    def cancelar_contratos_activos(empleado: Empleado) -> int:
        """Cancela todos los contratos activos de un empleado."""
        contratos_activos = empleado.contratos.filter(
            estado="ACTIVO",
        )
        count = contratos_activos.count()

        if count > 0:
            hoy = timezone.localdate()
            contratos_activos.update(estado="INACTIVO", activo=False, fecha_fin=hoy)
            logger.info(
                f"[EmpleadoBusiness] Cancelados {count} contratos del empleado {empleado.id}"
            )

        return count


class ContratoBusinessService:
    """Logica de negocio para Contrato."""

    @staticmethod
    @transaction.atomic
    def gestionar_contrato(empleado: Empleado, data: dict, contrato_existente=None) -> Contrato:
        """
        Orquesta la creacion o actualizacion de un contrato.
        Garantiza un unico contrato activo por empleado.
        """
        # Determinar estado final
        estado_final = data.get(
            "estado", contrato_existente.estado if contrato_existente else "ACTIVO"
        )

        # Un contrato INACTIVO/HISTORICO solo admite cambiar su estado (reactivarlo): la regla
        # estaba en el serializer, que este camino no ejecuta.
        if (
            contrato_existente
            and contrato_existente.estado != "ACTIVO"
            and estado_final != "ACTIVO"
        ):
            if set(data) - {"estado", "activo"}:
                raise ValidationError(
                    {
                        "estado": f"No se puede editar un contrato {contrato_existente.estado.lower()}. "
                        "Solo se puede cambiar su estado."
                    }
                )

        # Si el contrato quedara ACTIVO, desactivar contratos previos
        if estado_final == "ACTIVO":
            ContratoCRUDService.desactivar_contratos_previos(empleado, contrato_existente)

        # Actualizar o crear
        if contrato_existente:
            return ContratoCRUDService.actualizar_contrato(contrato_existente, data)
        else:
            return ContratoCRUDService.crear_contrato(empleado, data)

    @staticmethod
    def preparar_datos_contrato(data: dict, es_creacion: bool = True) -> dict:
        """Normaliza y valida payload de contrato.

        Los valores por defecto (montos en 0, estado ACTIVO) solo aplican al crear: un PATCH
        parcial no debe borrar el saldo de prestamos ni reactivar un contrato cancelado.
        """
        prepared_data = dict(data)

        # Normalizar fecha_fin vacia
        if "fecha_fin" in prepared_data and (
            prepared_data["fecha_fin"] == "" or prepared_data["fecha_fin"] is None
        ):
            prepared_data["fecha_fin"] = None

        # Normalizar montos a Decimal
        for campo in ["auxilio_transporte", "prestamos_empresa"]:
            if campo not in prepared_data and not es_creacion:
                continue
            if campo not in prepared_data or prepared_data[campo] is None:
                prepared_data[campo] = Decimal("0.00")
            elif isinstance(prepared_data[campo], str):
                prepared_data[campo] = Decimal(prepared_data[campo] or "0.00")

        # Default estado
        if es_creacion and ("estado" not in prepared_data or prepared_data["estado"] is None):
            prepared_data["estado"] = "ACTIVO"

        return prepared_data


class DevengoBusinessService:
    """Logica de negocio para Devengo (Nomina)."""

    @staticmethod
    def validar_contrato_activo(empleado: Empleado):
        """Valida que el empleado tenga un contrato activo."""
        if (
            not empleado.contratos.filter(
                activo=True,
                estado="ACTIVO",
            )
            .only("id")
            .exists()
        ):
            raise ValidationError(
                "No se puede registrar nomina: El empleado no tiene un contrato activo."
            )

    @staticmethod
    def validar_limite_dias_mes(
        empleado_id: int,
        periodo_mes: str,
        nuevos_dias: Decimal,
        devengo_id_excluir: int = None,
    ) -> dict:
        """
        Valida que la suma de dias pagados en un mes no exceda 31.
        """
        try:
            nuevos_dias = Decimal(str(nuevos_dias))
        except ValueError, TypeError:
            raise ValidationError("Los dias laborados deben ser un numero valido") from None

        # Sumar dias existentes (no anulados)
        qs = Devengo.objects.filter(empleado_id=empleado_id, periodo_mes=periodo_mes, anulado=False)

        if devengo_id_excluir:
            qs = qs.exclude(pk=devengo_id_excluir)

        total_dias = qs.aggregate(total=Sum("dias_laborados"))["total"] or Decimal("0")
        total_final = total_dias + nuevos_dias

        if total_final > Decimal("31"):
            raise ValidationError(
                f"El total de dias pagados en {periodo_mes} excederia el limite legal (31 dias). "
                f"Ya se han registrado {total_dias} dias. Con {nuevos_dias} dias adicionales, "
                f"el total seria {total_final} dias."
            )

        return {
            "total_dias": total_dias,
            "nuevos_dias": nuevos_dias,
            "total_final": total_final,
            "excede_limite": False,
        }

    @staticmethod
    def validar_duplicado(
        empleado_id: int,
        periodo_mes: str,
        fecha_pago,
        exclude_id: int = None,
    ) -> dict:
        """Valida que no exista un devengo duplicado para el mismo periodo y fecha.

        `exclude_id`: al editar una nomina existente, excluirla de la busqueda
        -- sin esto, toda edicion se detectaria a si misma como "duplicada".
        """
        # Normalizar fecha
        if isinstance(fecha_pago, str):
            try:
                fecha_pago_obj = datetime.strptime(fecha_pago, "%Y-%m-%d").date()
            except ValueError, TypeError:
                return None
        else:
            fecha_pago_obj = fecha_pago

        qs = Devengo.objects.filter(
            empleado_id=empleado_id,
            periodo_mes=periodo_mes,
            fecha_pago=fecha_pago_obj,
            anulado=False,
        )
        if exclude_id:
            qs = qs.exclude(pk=exclude_id)
        existente = qs.only("id", "periodo_mes", "fecha_pago").first()

        if existente:
            return {
                "error": "Ya existe una nomina para este empleado, periodo y fecha de pago.",
                "detail": f"Ya existe una nomina registrada para el periodo {periodo_mes} "
                f"con fecha de pago {fecha_pago_obj.strftime('%Y-%m-%d')}.",
                "devengo_existente_id": existente.id,
                "periodo_mes": periodo_mes,
                "fecha_pago": fecha_pago_obj.strftime("%Y-%m-%d"),
                "code": "duplicate_nomina",
            }
        return None

    @staticmethod
    def validar_no_solapamiento(
        empleado_id: int,
        fecha_inicio,
        fecha_fin,
        periodo_mes: str,
        devengo_id_excluir: int = None,
    ) -> None:
        """
        Rechaza una nomina cuyo rango laborado se solape con otra nomina
        activa del mismo empleado (mision PERIODOS-NOMINA-01, 2026-09-11).

        Si la nomina entrante no trae fecha_inicio/fecha_fin (flujo legado
        de solo periodo_mes), compara contra otras nominas del empleado que
        tampoco tengan fechas y compartan el mismo periodo_mes -- no se
        puede comparar rangos que no existen.
        """
        qs = Devengo.objects.filter(
            empleado_id=empleado_id,
            anulado=False,
        )
        if devengo_id_excluir:
            qs = qs.exclude(pk=devengo_id_excluir)

        if fecha_inicio and fecha_fin:
            qs = qs.filter(
                Q(
                    fecha_inicio__isnull=False,
                    fecha_fin__isnull=False,
                    fecha_inicio__lte=fecha_fin,
                    fecha_fin__gte=fecha_inicio,
                )
            )
        else:
            qs = qs.filter(
                Q(fecha_inicio__isnull=True) | Q(fecha_fin__isnull=True),
                periodo_mes=periodo_mes,
            )

        conflicto = qs.only("id", "periodo_mes", "fecha_inicio", "fecha_fin").first()
        if conflicto:
            raise ValidationError(
                {
                    "fecha_inicio": (
                        f"Ya existe una nomina activa (ID {conflicto.id}) que cubre dias "
                        f"solapados para este empleado en el periodo {conflicto.periodo_mes}."
                    )
                }
            )

    @staticmethod
    @transaction.atomic
    def procesar_devengo(
        empleado: Empleado,
        contrato: Contrato,
        data: dict,
        instance: Devengo = None,
        historico: bool = False,
    ) -> Devengo:
        """
        Orquesta el procesamiento completo de un devengo (`historico=True`: nomina ya pagada, sin DIAN):
        - Validaciones de negocio
        - Calculos de nomina
        - Prestamos: la cuota baja el saldo del contrato (se devuelve al eliminar o anular) y no
          puede superarlo
        - Persistencia
        """
        # Validaciones
        if not empleado:
            raise ValidationError({"empleado": "Debe especificar un empleado valido."})
        if not contrato:
            raise ValidationError({"contrato": "Debe especificar un contrato valido."})

        if contrato.empleado_id != empleado.id:
            raise ValidationError({"contrato": "El contrato no pertenece al empleado indicado."})

        if empleado.estado == "RETIRADO":
            raise ValidationError(
                {"empleado": "No se puede registrar nomina a un empleado retirado."}
            )

        if contrato.estado != "ACTIVO" or not contrato.activo:
            raise ValidationError(
                {
                    "contrato": f"No se puede registrar nomina: El contrato no esta activo "
                    f"(estado actual: {contrato.estado})."
                }
            )

        if instance and instance.anulado:
            raise ValidationError({"anulado": "No se puede actualizar una nomina anulada."})

        # Rediseño UI (2026-10-29): aprobada o pagada queda bloqueada; para corregirla se anula
        # (si aun no se pago) y se recalcula.
        if instance and instance.estado_pago != "PENDIENTE":
            raise ValidationError(
                {
                    "estado_pago": "No se puede editar una nomina ya aprobada o pagada: "
                    "quedo bloqueada al aprobarse."
                }
            )

        # WARNING: mision PERIODOS-NOMINA-01 (2026-09-11): lock de fila para
        # serializar creaciones concurrentes del mismo empleado -- sin esto,
        # dos requests simultaneos pueden pasar ambos la validacion de
        # solapamiento/duplicado (lectura) antes de que cualquiera persista.
        # El UniqueConstraint de DB sigue siendo la ultima linea de defensa.
        Empleado.objects.select_for_update().get(pk=empleado.id)

        # Extraer datos
        dias_laborados = data.get("dias_laborados", instance.dias_laborados if instance else 30)

        # En una edicion parcial (PATCH) lo que no viene conserva el valor de la nomina: el
        # serializer no aplica sus defaults en partial, y recalcular con 0 borraba los
        # otros devengos, prestamos, descuentos y horas extras ya registrados.
        def _valor(campo, defecto=Decimal("0")):
            if campo in data:
                return data[campo]
            return getattr(instance, campo) if instance else defecto

        otros_devengos = _valor("otros_devengos")
        prestamos = _valor("prestamos")
        periodo_mes = data.get("periodo_mes")
        fecha_inicio = data.get("fecha_inicio", instance.fecha_inicio if instance else None)
        fecha_fin = data.get("fecha_fin", instance.fecha_fin if instance else None)

        # Validar limite de dias
        if periodo_mes and dias_laborados:
            DevengoBusinessService.validar_limite_dias_mes(
                empleado_id=empleado.id,
                periodo_mes=periodo_mes,
                nuevos_dias=dias_laborados,
                devengo_id_excluir=instance.pk if instance else None,
            )

        # Validar no-solapamiento de dias laborados con otra nomina activa
        DevengoBusinessService.validar_no_solapamiento(
            empleado_id=empleado.id,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
            periodo_mes=periodo_mes,
            devengo_id_excluir=instance.pk if instance else None,
        )

        # Calcular nomina
        calculo = NominaCalculationService.calcular_liquidacion(
            contrato=contrato,
            dias_laborados=dias_laborados,
            otros_devengos=otros_devengos,
            prestamos=prestamos,
            descuentos_operativos=_valor("descuentos_operativos"),
            horas_extras_diurnas=_valor("horas_extras_diurnas", 0),
            horas_extras_nocturnas=_valor("horas_extras_nocturnas", 0),
            recargo_nocturno_horas=_valor("recargo_nocturno_horas", 0),
            recargo_festivo_horas=_valor("recargo_festivo_horas", 0),
        )

        # Preparar datos finales
        data["salario_base"] = Decimal(calculo["salario_base"])
        data["auxilio_transporte"] = Decimal(calculo["auxilio_transporte"])
        data["valor_horas_extras"] = Decimal(calculo["valor_horas_extras"])
        data["salud_empleado"] = Decimal(calculo["salud_empleado"])
        data["pension_empleado"] = Decimal(calculo["pension_empleado"])
        data["neto_pagar"] = Decimal(calculo["neto_pagar"])

        # Crear o actualizar — el @transaction.atomic del metodo ya cubre todo el bloque
        if instance:
            # Solo un cambio de cuota o de contrato mueve el saldo: editar otro dato de una nomina
            # anterior al descuento automatico no se lo aplica de golpe.
            cambia_contrato = contrato.pk != instance.contrato_id
            cambia_cuota = Decimal(str(prestamos)) != instance.prestamos
            if cambia_contrato:
                DevengoCRUDService.ajustar_prestamo(instance, Decimal("0"))
            devengo = DevengoCRUDService.actualizar_devengo(instance, data)
            if cambia_contrato or cambia_cuota:
                DevengoBusinessService._restar_cuota_prestamo(devengo)
        elif historico or not parametros_activos(contrato.tipo, contrato).flag(
            "naturaleza", "nomina_electronica"
        ):
            # Nomina ya pagada (carga historica) o contrato cuya plantilla no transmite nomina
            # electronica (honorarios): se registra con el calculo del ERP pero sin consumir
            # consecutivos de la resolucion ni generar el XML de nomina electronica.
            data_copy = data.copy()
            data_copy.pop("empleado", None)
            devengo = DevengoCRUDService.crear_devengo(empleado, data_copy)
        else:
            # FASE 1: Resolucion DIAN
            from django.utils.dateparse import parse_date as _parse_date

            from apps.empleados.models import ResolucionDIAN, TransmisionNominaDIAN

            fecha_pago = data.get("fecha_pago")
            if not fecha_pago:
                fecha_pago = timezone.localdate()
            elif isinstance(fecha_pago, str):
                parsed = _parse_date(fecha_pago)
                fecha_pago = parsed if parsed else timezone.localdate()
            elif isinstance(fecha_pago, datetime):
                fecha_pago = fecha_pago.date()

            # Prioridad 1: resolución asignada específicamente al empleado
            resolucion_activa = None
            if empleado.resolucion_dian_id:
                resolucion_activa = (
                    ResolucionDIAN.objects.filter(
                        id=empleado.resolucion_dian_id,
                        vigente=True,
                        fecha_inicio__lte=fecha_pago,
                        fecha_fin__gte=fecha_pago,
                    )
                    .select_for_update()
                    .first()
                )

            # Prioridad 2: resolución activa general (fallback)
            if not resolucion_activa:
                resolucion_activa = (
                    ResolucionDIAN.objects.filter(
                        vigente=True,
                        fecha_inicio__lte=fecha_pago,
                        fecha_fin__gte=fecha_pago,
                    )
                    .select_for_update()
                    .first()
                )

            if not resolucion_activa:
                logger.warning(
                    "[DIAN-NOMINA] Sin resolucion activa. fecha_pago=%s",
                    fecha_pago,
                )
                raise ValidationError(
                    {
                        "resolucion": (
                            "No existe una resolucion DIAN activa y vigente para la fecha de pago "
                            f"{fecha_pago}. Configure una resolucion en Nomina Electronica."
                        )
                    }
                )

            consecutivo_actual = resolucion_activa.consecutivo

            # Defensa en profundidad: verifica rango inferior
            # (invariante garantizado por ResolucionDIAN.save(), pero auditado aqui)
            if consecutivo_actual < resolucion_activa.rango_desde:
                logger.error(
                    "[DIAN-NOMINA] Consecutivo %s fuera del rango autorizado [%s-%s]. "
                    "resolucion_uuid=%s",
                    consecutivo_actual,
                    resolucion_activa.rango_desde,
                    resolucion_activa.rango_hasta,
                    resolucion_activa.uuid,
                )
                raise ValidationError(
                    {
                        "resolucion": (
                            f"El consecutivo actual ({consecutivo_actual}) esta por debajo del "
                            f"rango autorizado ({resolucion_activa.rango_desde}). "
                            "Corrija la resolucion en Configuracion > Nomina Electronica."
                        )
                    }
                )

            if consecutivo_actual > resolucion_activa.rango_hasta:
                logger.error(
                    "[DIAN-NOMINA] Resolucion agotada. consecutivo=%s rango_hasta=%s. "
                    "resolucion_uuid=%s",
                    consecutivo_actual,
                    resolucion_activa.rango_hasta,
                    resolucion_activa.uuid,
                )
                raise ValidationError(
                    {
                        "resolucion": (
                            f"La resolucion {resolucion_activa.numero_resolucion} ha agotado "
                            f"sus consecutivos disponibles (ultimo: {resolucion_activa.rango_hasta}). "
                            "Solicite una nueva resolucion a la DIAN."
                        )
                    }
                )

            # Remover 'empleado' de data para evitar conflicto con crear_devengo
            data_copy = data.copy()
            data_copy.pop("empleado", None)
            devengo = DevengoCRUDService.crear_devengo(empleado, data_copy)

            # Generar numero de documento, CUNE y XML NominaIndividual firmado
            # (DEUDA-11 -- ver apps/empleados/services/dian/, formula/
            # estructura NO verificadas contra el Anexo Tecnico oficial, mismo
            # criterio que DIANAdapter en apps/core/dian/adapters.py).
            numero_documento = resolucion_activa.formar_consecutivo(consecutivo_actual)
            xml_firmado, cune = DevengoBusinessService._generar_xml_nomina_dian(
                devengo=devengo,
                empleado=empleado,
                contrato=contrato,
                resolucion=resolucion_activa,
                numero_documento=numero_documento,
                fecha_pago=fecha_pago,
            )

            TransmisionNominaDIAN.objects.create(
                devengo=devengo,
                resolucion=resolucion_activa,
                numero_documento=numero_documento,
                cune=cune,
                estado_dian="PENDIENTE",
                xml_enviado=xml_firmado,
            )

            # Incrementar consecutivo
            resolucion_activa.consecutivo = consecutivo_actual + 1
            resolucion_activa.save(update_fields=["consecutivo"])

        # Una carga historica no: el saldo del contrato ya refleja lo que se descontó entonces.
        if instance is None and not historico:
            DevengoBusinessService._restar_cuota_prestamo(devengo)

        return devengo

    @staticmethod
    def _restar_cuota_prestamo(devengo: Devengo) -> None:
        """Resta la cuota del saldo del contrato; si no alcanza, rechaza (la transaccion se deshace)."""
        cuota = Decimal(str(devengo.prestamos or 0))
        disponible = DevengoCRUDService.ajustar_prestamo(devengo, cuota)
        if disponible < cuota:
            raise ValidationError(
                {
                    "prestamos": f"El monto a descontar ({formatear_cop(cuota)}) supera el prestamo "
                    f"disponible en el contrato ({formatear_cop(disponible)})."
                }
            )

    @staticmethod
    def _generar_xml_nomina_dian(
        devengo: Devengo,
        empleado: Empleado,
        contrato: Contrato,
        resolucion,
        numero_documento: str,
        fecha_pago,
    ) -> tuple[str, str]:
        """
        Construye el DTO de Nomina Electronica, calcula el CUNE y genera el
        XML NominaIndividual firmado (DEUDA-11). Retorna (xml_firmado_str,
        cune). Ver apps/empleados/services/dian/ -- formula CUNE y
        estructura XML NO verificadas contra el Anexo Tecnico oficial (mismo
        criterio de honestidad que DIANAdapter, apps/core/dian/adapters.py).

        Si `apps.core.dian.XadesSignerService` no tiene certificado
        configurado (`settings.DIAN_CERT_P12` vacio), retorna el XML sin
        firmar -- mismo comportamiento "modo borrador" que Factura
        Electronica (ver apps/core/dian/xades_signer.py).
        """
        from apps.core.dian import XadesSignerService
        from apps.empleados.services.dian import CuneService, NominaXMLBuilderService
        from apps.empresa.models import Empresa

        empresa = Empresa.get_solo()
        if empresa is None or not empresa.nit:
            # Sin empleador no hay XML de nomina electronica (antes: 500 por empresa None).
            raise ValidationError(
                {
                    "empresa": "Configure los datos de la empresa (NIT) antes de liquidar "
                    "nomina con resolucion DIAN activa."
                }
            )

        ahora = timezone.now()
        fec_nie = fecha_pago.isoformat() if hasattr(fecha_pago, "isoformat") else str(fecha_pago)
        hor_nie = ahora.strftime("%H:%M:%S") + "-05:00"

        total_devengado = (
            devengo.salario_base
            + devengo.auxilio_transporte
            + devengo.valor_horas_extras
            + devengo.otros_devengos
        )
        total_deducciones = (
            devengo.salud_empleado
            + devengo.pension_empleado
            + devengo.prestamos
            + devengo.descuentos_operativos
        )

        dto = {
            "num_nie": numero_documento,
            "fec_nie": fec_nie,
            "hor_nie": hor_nie,
            "tipo_xml": "102",
            "tip_amb": "2",
            "periodo": {
                "fecha_ingreso": empleado.fecha_ingreso.isoformat()
                if empleado.fecha_ingreso
                else "",
                "fecha_liquidacion_inicio": devengo.fecha_inicio.isoformat()
                if devengo.fecha_inicio
                else "",
                "fecha_liquidacion_fin": devengo.fecha_fin.isoformat() if devengo.fecha_fin else "",
                "tiempo_laborado_dias": devengo.dias_laborados,
            },
            "empleador": {
                "nit": empresa.nit,
                "dv": empresa.dv or "0",
                "razon_social": empresa.razon_social,
                "direccion": empresa.direccion,
                "ciudad": empresa.ciudad,
            },
            "trabajador": {
                "tipo_documento": empleado.tipo_documento,
                "numero_documento": empleado.numero_documento,
                "primer_apellido": empleado.primer_apellido,
                "segundo_apellido": empleado.segundo_apellido,
                "primer_nombre": empleado.primer_nombre,
                "segundo_nombre": empleado.segundo_nombre,
                "tipo_contrato": contrato.tipo,
                "cargo": contrato.cargo,
                "salario": contrato.salario_mensual,
            },
            "pago": {"forma": "1", "metodo": "42", "fecha_pago": fec_nie},
            "devengados": {
                "dias_trabajados": devengo.dias_laborados,
                "salario_basico": devengo.salario_base,
                "auxilio_transporte": devengo.auxilio_transporte,
                "horas_extras": devengo.valor_horas_extras,
                "otros": devengo.otros_devengos,
                "total": total_devengado,
            },
            "deducciones": {
                "salud": devengo.salud_empleado,
                "pension": devengo.pension_empleado,
                "otros": devengo.prestamos + devengo.descuentos_operativos,
                "total": total_deducciones,
            },
            "total_pago": devengo.neto_pagar,
            "resolucion": {
                "numero_autorizacion": resolucion.numero_resolucion,
                "prefijo": resolucion.prefijo,
                "desde": resolucion.rango_desde,
                "hasta": resolucion.rango_hasta,
                "fecha_inicio": resolucion.fecha_inicio.isoformat(),
                "fecha_fin": resolucion.fecha_fin.isoformat(),
            },
        }

        cune = CuneService.calcular(
            num_nie=numero_documento,
            fec_nie=fec_nie,
            hor_nie=hor_nie,
            val_dev=total_devengado,
            val_ded=total_deducciones,
            val_pag=devengo.neto_pagar,
            nit_empleador=empresa.nit,
            num_doc_trabajador=empleado.numero_documento,
            cl_tec=resolucion.clave_tecnica,
            tipo_xml="102",
            tip_amb="2",
        )

        xml_sin_firmar = NominaXMLBuilderService.build(dto, cune)
        xml_firmado = XadesSignerService.sign(xml_sin_firmar)
        return xml_firmado.decode("utf-8"), cune

    @staticmethod
    @transaction.atomic
    def anular_devengo(devengo: Devengo) -> Devengo:
        """Anula un devengo y maneja implicaciones contables."""
        if devengo.anulado:
            raise ValidationError({"anulado": "La nomina ya esta anulada."})
        if devengo.estado_pago == "PAGADO":
            raise ValidationError(
                {
                    "estado_pago": "No se puede anular una nomina ya pagada: el dinero salio. "
                    "Registre el reintegro o el ajuste correspondiente."
                }
            )

        _cancelar_solicitudes_pendientes(devengo.uuid, "El devengo fue anulado.")
        return DevengoCRUDService.anular_devengo(devengo)

    @staticmethod
    @transaction.atomic
    def anular_contabilizada(devengo: Devengo, motivo: str, perfil=None) -> Devengo:
        """Correccion del ADMIN (decision del usuario 2026-11-23): anula una nomina APROBADA o PAGADA.

        Conserva la nomina anulada con quien y por que; elimina su asiento sin reverso (con copia). No
        devuelve dinero ni cambia lo reportado a la PILA o a la DIAN.
        """
        motivo = (motivo or "").strip()
        if len(motivo) < 15:
            raise ValidationError({"motivo": "Explique el motivo (minimo 15 caracteres)."})
        devengo = Devengo.objects.select_for_update().get(pk=devengo.pk)
        if devengo.anulado:
            raise ValidationError({"anulado": "La nomina ya esta anulada."})
        from apps.empleados.models import TransmisionNominaDIAN

        if TransmisionNominaDIAN.objects.filter(devengo=devengo, estado_dian="ACEPTADO").exists():
            raise ValidationError(
                {"transmision": "La DIAN acepto el documento: emita la nota de ajuste."}
            )
        from apps.contabilidad.services.business_service import ContabilidadBusinessService
        from apps.empleados.services.eliminacion_definitiva import _guardar_copia

        asientos = ContabilidadBusinessService.eliminar_asientos_de_origen(
            "empleados", "Devengo", devengo.pk, motivo
        )
        if asientos:
            _guardar_copia(f"asiento_nomina_{devengo.pk}", asientos, motivo, perfil)
        quien = getattr(getattr(perfil, "user", None), "email", "") or "ADMIN"
        nota = f"Anulada ({devengo.estado_pago}) por {quien}: {motivo}"
        devengo.observaciones = f"{devengo.observaciones or ''} | {nota}".strip(" |")
        devengo.save(update_fields=["observaciones"])
        _cancelar_solicitudes_pendientes(devengo.uuid, "El devengo fue anulado.")
        return DevengoCRUDService.anular_devengo(devengo)

    @staticmethod
    @transaction.atomic
    def eliminar_devengo(devengo: Devengo) -> int:
        """Elimina un devengo pendiente.

        Una nomina aprobada/pagada, de un periodo ya aprobado/pagado/cerrado o con documento
        electronico aceptado por la DIAN es evidencia contable: no se elimina, se anula.
        """
        if devengo.estado_pago != "PENDIENTE":
            raise ValidationError(
                {"estado_pago": "No se puede eliminar una nomina aprobada o pagada; anulela."}
            )
        if devengo.periodo_id and devengo.periodo.estado in {"APROBADO", "PAGADO", "CERRADO"}:
            raise ValidationError(
                {
                    "periodo": f"No se puede eliminar una nomina de un periodo "
                    f"{devengo.periodo.get_estado_display().lower()}; anulela."
                }
            )
        from apps.empleados.models import TransmisionNominaDIAN

        if TransmisionNominaDIAN.objects.filter(devengo=devengo, estado_dian="ACEPTADO").exists():
            raise ValidationError(
                {"transmision": "La DIAN ya acepto el documento electronico; anule la nomina."}
            )

        _cancelar_solicitudes_pendientes(devengo.uuid, "El devengo fue eliminado.")
        return DevengoCRUDService.eliminar_devengo(devengo)

    # ── DEUDA-31: aprobacion/pago INDIVIDUAL por empleado ────────────────
    # (AUDITORIA_FLUJO_EMPLEADOS.md -- hasta ahora aprobar_periodo()/
    # marcar_pagado() de PeriodoNominaBusinessService solo actuaban sobre
    # TODOS los Devengo del periodo a la vez). Mismo patron exacto que esa
    # maquina de nivel-periodo (enviar_a_revision/aplicar_aprobacion_desde_
    # centro/aplicar_rechazo_desde_centro/marcar_pagado), reutilizando el
    # mismo motor generico de approvals con objeto_uuid=Devengo.uuid en vez
    # de PeriodoNomina.uuid. No reemplaza el estado del periodo -- ambas
    # maquinas conviven: el periodo sigue siendo el registro de lote, esto
    # es una capa de detalle mas fina dentro de ese mismo periodo.

    TRANSICIONES_VALIDAS_PAGO = {
        "PENDIENTE": {"APROBADO"},
        "APROBADO": {"PAGADO", "PENDIENTE"},
        "PAGADO": set(),
    }

    @staticmethod
    def _validar_transicion_pago(devengo: Devengo, estado_destino: str):
        permitidos = DevengoBusinessService.TRANSICIONES_VALIDAS_PAGO.get(
            devengo.estado_pago, set()
        )
        if estado_destino not in permitidos:
            estados_display = dict(Devengo.ESTADOS_PAGO)
            actual = estados_display.get(devengo.estado_pago, devengo.estado_pago)
            destino = estados_display.get(estado_destino, estado_destino)
            raise ValidationError(
                {
                    "estado_pago": f'No se puede pasar esta nomina individual de "{actual}" '
                    f'a "{destino}".'
                }
            )

    @staticmethod
    @transaction.atomic
    def enviar_a_revision_individual(devengo: Devengo, usuario=None) -> Devengo:
        """Crea (o reutiliza, idempotente) la SolicitudAprobacion individual
        de este Devengo -- no cambia estado_pago todavia, eso solo ocurre al
        aprobar/rechazar via el Centro de Aprobaciones."""
        DevengoBusinessService._validar_transicion_pago(devengo, "APROBADO")
        if devengo.anulado:
            raise ValidationError({"devengo": "No se puede revisar una nomina anulada."})

        from apps.approvals.models import SolicitudAprobacion
        from apps.approvals.services.business_service import ApprovalBusinessService

        ok_sol, error_sol, _status = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
            objeto_uuid=devengo.uuid,
            solicitante=usuario,
        )
        if not ok_sol:
            raise ValidationError({"solicitud_aprobacion": error_sol})
        return devengo

    @staticmethod
    @transaction.atomic
    def aprobar_individual(devengo: Devengo, aprobado_por) -> Devengo:
        """FASE equivalente a PeriodoNominaBusinessService.aprobar_periodo():
        este metodo de bajo nivel solo lo invoca
        aplicar_aprobacion_individual_desde_centro() -- nunca un endpoint
        publico directo (mismo criterio: aprobar siempre pasa por el Centro
        de Aprobaciones, backend valida siempre)."""
        DevengoBusinessService._validar_transicion_pago(devengo, "APROBADO")
        return DevengoCRUDService.actualizar_estado_pago(
            devengo,
            "APROBADO",
            aprobado_por=aprobado_por,
            fecha_aprobacion=timezone.now(),
        )

    @staticmethod
    @transaction.atomic
    def aplicar_aprobacion_individual_desde_centro(
        devengo_uuid: str, usuario=None, observacion: str = ""
    ):
        """UNICO camino real a APROBADO -- invocado por
        ApprovalBusinessService.aprobar() via el registry (approvals/
        services/business_service.py::_aprobar_pago_nomina_individual)."""
        devengo = Devengo.objects.select_for_update().filter(uuid=devengo_uuid).first()
        if not devengo:
            return False, {"error": "devengo_no_encontrado", "message": "La nomina no existe."}, 404
        if devengo.estado_pago == "APROBADO":
            return True, devengo, 200
        try:
            devengo = DevengoBusinessService.aprobar_individual(devengo, aprobado_por=usuario)
            return True, devengo, 200
        except ValidationError as e:
            return False, e.detail if hasattr(e, "detail") else {"detail": str(e)}, 400

    @staticmethod
    @transaction.atomic
    def aplicar_rechazo_individual_desde_centro(devengo_uuid: str, usuario=None, motivo: str = ""):
        """Devuelve esta nomina individual a PENDIENTE para permitir
        corregirla (anular + recrear, Devengo sigue siendo inmutable) antes
        de re-enviarla a revision."""
        devengo = Devengo.objects.select_for_update().filter(uuid=devengo_uuid).first()
        if not devengo:
            return False, {"error": "devengo_no_encontrado", "message": "La nomina no existe."}, 404
        if devengo.estado_pago != "APROBADO":
            return True, devengo, 200
        DevengoCRUDService.actualizar_estado_pago(devengo, "PENDIENTE")
        devengo.refresh_from_db()
        return True, devengo, 200

    @staticmethod
    @transaction.atomic
    def marcar_pagado_individual(devengo: Devengo, pagado_por, fecha_pago_real=None) -> Devengo:
        """Registro MANUAL de 'se pago esta nomina individual' -- mismo
        supuesto documentado que PeriodoNominaBusinessService.marcar_pagado():
        no existe integracion real con Bancos, no ejecuta ninguna
        transferencia. Requiere que esta nomina individual ya este APROBADA
        (no se puede pagar lo que nunca se aprobo)."""
        DevengoBusinessService._validar_transicion_pago(devengo, "PAGADO")
        return DevengoCRUDService.actualizar_estado_pago(
            devengo,
            "PAGADO",
            pagado_por=pagado_por,
            fecha_pago_real=fecha_pago_real or timezone.localdate(),
        )


def aplicar_politica_de_aprobacion(tipo_documento: str, objeto_uuid, perfil) -> list[str]:
    """
    Politica del usuario (2026-10-24, memoria.md; extendida a nomina 2026-10-27).

    Vigente desde 2026-11-23 (decision del usuario, revierte el bloqueo A7 de 2026-10-30): lo que
    envia a revision un ADMIN se autoaprueba por el motor generico; lo del OPERADOR espera al ADMIN.
    """
    rol = getattr(getattr(perfil, "user", None), "rol", None)
    if rol != "ADMIN":
        return []
    from apps.approvals.models import SolicitudAprobacion
    from apps.approvals.services.business_service import ApprovalBusinessService

    solicitud = SolicitudAprobacion.objects.filter(
        tipo_documento=tipo_documento,
        objeto_uuid=objeto_uuid,
        estado=SolicitudAprobacion.Estado.PENDIENTE,
    ).first()
    if solicitud is None:
        return []
    ok, resultado, _codigo = ApprovalBusinessService.aprobar(
        str(solicitud.uuid), perfil, "Autoaprobada: enviada por un ADMIN"
    )
    if ok:
        return []
    return [(resultado or {}).get("message") or "No se pudo autoaprobar."]


class PeriodoNominaBusinessService:
    """
    Orquestacion del ciclo de vida de un PeriodoNomina (mision nomina
    2026-08-21). NO calcula montos por si mismo -- delega siempre a
    DevengoBusinessService.procesar_devengo() (el mismo motor ya existente
    y probado), una vez por empleado elegible. Devengo sigue siendo la
    unica fuente de verdad del calculo individual.

    Ver docs/nomina/NOMINA_FLUJO_EMPRESARIAL.md para el detalle completo
    de cada transicion y las suposiciones documentadas donde no habia
    evidencia normativa (Regla Critica de la mision: documentar, no inventar).
    """

    # Mapa de transiciones legales -- una sola fuente de verdad para toda
    # validacion de estado (FASE 3/FASE 27: "nomina aprobada -> no modificar
    # libremente").
    TRANSICIONES_VALIDAS = {
        "ABIERTO": {"PRELIQUIDADO", "ANULADO", "BLOQUEADO"},
        "PRELIQUIDADO": {"EN_REVISION", "ABIERTO", "ANULADO", "BLOQUEADO"},
        "EN_REVISION": {"APROBADO", "PRELIQUIDADO", "ANULADO", "BLOQUEADO"},
        "APROBADO": {"PAGADO", "ANULADO", "BLOQUEADO"},
        "PAGADO": {"CERRADO"},
        "CERRADO": set(),
        "ANULADO": set(),
        "BLOQUEADO": set(),  # se desbloquea con desbloquear_periodo(), no con transicionar()
    }

    @staticmethod
    def _validar_transicion(periodo: PeriodoNomina, estado_destino: str):
        permitidos = PeriodoNominaBusinessService.TRANSICIONES_VALIDAS.get(periodo.estado, set())
        if estado_destino not in permitidos:
            # Mensaje en lenguaje de usuario: nunca mostrar los codigos internos
            # del estado (ABIERTO/EN_REVISION/...) en crudo, siempre su etiqueta
            # legible (ESTADOS ya trae esa traduccion, la misma que get_estado_display()).
            estados_display = dict(PeriodoNomina.ESTADOS)
            actual = estados_display.get(periodo.estado, periodo.estado)
            destino = estados_display.get(estado_destino, estado_destino)
            siguientes = [estados_display.get(e, e) for e in sorted(permitidos)]
            raise ValidationError(
                {
                    "estado": f'No se puede pasar el periodo de "{actual}" a "{destino}". '
                    f'Desde "{actual}" solo puede pasar a: '
                    f"{', '.join(siguientes) if siguientes else 'ningun otro estado (es un estado final)'}."
                }
            )

    @staticmethod
    @transaction.atomic
    def crear_periodo(data: dict, creado_por=None) -> PeriodoNomina:
        """Crea un periodo en ABIERTO. La unicidad periodo_mes (entre
        periodos no ANULADOS) la garantiza el constraint de base de datos --
        aqui solo se traduce a un error legible."""
        try:
            return PeriodoNominaCRUDService.crear_periodo(data, creado_por)
        except Exception as exc:
            if "uniq_periodo_nomina_activo_mes" in str(exc):
                raise ValidationError(
                    {
                        "periodo_mes": f"Ya existe un periodo de nomina activo para {data.get('periodo_mes')} que inicia el {data.get('fecha_inicio')}."
                    }
                ) from exc
            raise

    @staticmethod
    @transaction.atomic
    def preliquidar_periodo(periodo: PeriodoNomina) -> dict:
        """
        FASE 7 de la mision: periodo -> empleados elegibles -> contratos ->
        NominaCalculationService (via procesar_devengo) -> Devengos.

        SUPUESTO DOCUMENTADO (sin evidencia normativa de un flujo de
        "novedades" separado -- ver NOMINA_BASELINE.md bloqueador #2): al no
        existir hoy un modelo Novedad, la preliquidacion genera el devengo
        BASE de cada empleado elegible (salario/auxilio/deducciones de ley,
        30 dias, sin horas extras/prestamos/descuentos) usando el mismo
        procesar_devengo() que ya usa la creacion individual. Si un empleado
        especifico necesita horas extras/descuentos reales, se corrige
        despues con el patron ya existente (anular ese devengo puntual +
        crear uno nuevo con los valores correctos vinculado al mismo
        periodo) -- consistente con la Regla de Inmutabilidad (FASE 11), sin
        inventar edicion de devengos ya creados.

        Cada empleado se procesa en su propia unidad atomica (no todo o
        nada): un fallo puntual (ej. limite de dias, sin resolucion DIAN
        vigente) no bloquea al resto de la nomina de la empresa -- se
        reporta en 'fallidos', no se descarta silenciosamente.

        WARNING [mision "correccion arquitectonica" nomina, 2026-09-10]: esto
        sigue siendo una BASE de 30 dias identica para todos -- util como
        punto de partida rapido, NUNCA como sustituto de la liquidacion real
        de cada empleado. Para dias_laborados individuales (8, 15, 5...) use
        la liquidacion individual: POST /devengos/ con el campo `periodo`
        (ver DevengoSerializer.periodo) -- ese es el flujo correcto y
        recomendado; preliquidar_periodo() no debe ser la unica via para
        cerrar un periodo con datos reales.
        """
        PeriodoNominaBusinessService._validar_transicion(periodo, "PRELIQUIDADO")

        empleados = EmpleadoSelector.get_disponibles_para_periodo(
            fecha_inicio=periodo.fecha_inicio,
            fecha_fin=periodo.fecha_fin,
        )

        creados, fallidos = [], []
        for empleado in empleados:
            contrato = ContratoSelector.get_activo_for_empleado(empleado.id)
            if not contrato:
                fallidos.append(
                    {"empleado_uuid": str(empleado.uuid), "error": "Sin contrato activo."}
                )
                continue
            try:
                with transaction.atomic():
                    devengo = DevengoBusinessService.procesar_devengo(
                        empleado=empleado,
                        contrato=contrato,
                        data={
                            "contrato": contrato,
                            "dias_laborados": Decimal("30"),
                            "periodo_mes": periodo.periodo_mes,
                            "fecha_inicio": periodo.fecha_inicio,
                            "fecha_fin": periodo.fecha_fin,
                            "fecha_pago": periodo.fecha_pago,
                        },
                    )
                    devengo.periodo = periodo
                    devengo.save(update_fields=["periodo"])
                creados.append(
                    {"empleado_uuid": str(empleado.uuid), "devengo_uuid": str(devengo.uuid)}
                )
            except ValidationError as exc:
                fallidos.append(
                    {
                        "empleado_uuid": str(empleado.uuid),
                        "error": str(exc.detail if hasattr(exc, "detail") else exc),
                    }
                )

        if not creados:
            # BUG REAL encontrado en la certificacion E2E de DEUDA-31
            # (2026-10-09): `empleados` ya excluye (via EmpleadoSelector.
            # get_disponibles_para_periodo()) a quien ya tiene un Devengo
            # activo en este rango -- si TODOS los elegibles ya se
            # liquidaron individualmente (DEUDA-25-CERRADO, la via
            # recomendada), `empleados` llega vacio, `fallidos` tambien
            # (el for nunca corrio), y esto lanzaba igual "Ningun empleado
            # elegible pudo preliquidarse" aunque el periodo SI estuviera
            # completamente liquidado -- bloqueaba para siempre la unica
            # transicion ABIERTO->PRELIQUIDADO, dejando el periodo sin
            # poder avanzar nunca a EN_REVISION/APROBADO/PAGADO/CERRADO.
            # "Nada que preliquidar porque ya esta todo liquidado" no es
            # el mismo caso que "fallo preliquidando a todos" -- solo el
            # segundo debe seguir siendo un error.
            if fallidos:
                raise ValidationError(
                    {
                        "periodo": 'Ningun empleado elegible pudo preliquidarse. Revise los errores en "fallidos".',
                        "fallidos": fallidos,
                    }
                )
            if not periodo.devengos.filter(anulado=False).exists():
                raise ValidationError(
                    {"periodo": "No hay empleados elegibles para preliquidar en este periodo."}
                )

        PeriodoNominaCRUDService.actualizar_estado(periodo, "PRELIQUIDADO")
        logger.info(
            "[PeriodoNominaBusiness] Periodo ID=%s preliquidado: %s creados, %s fallidos",
            periodo.id,
            len(creados),
            len(fallidos),
        )
        return {"creados": creados, "fallidos": fallidos}

    @staticmethod
    @transaction.atomic
    def enviar_a_revision(periodo: PeriodoNomina, usuario=None) -> PeriodoNomina:
        """LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): al
        entrar a EN_REVISION se crea la SolicitudAprobacion real (idempotente
        -- mismo criterio que Requisicion/OrdenCompra). `usuario`: si no
        viene explicito, cae a `periodo.creado_por` (campo real del modelo,
        a diferencia de OrdenCompra que no lo tenia)."""
        PeriodoNominaBusinessService._validar_transicion(periodo, "EN_REVISION")
        if not periodo.devengos.filter(anulado=False).exists():
            raise ValidationError(
                {"periodo": "No hay devengos activos para revisar en este periodo."}
            )
        periodo = PeriodoNominaCRUDService.actualizar_estado(periodo, "EN_REVISION")

        solicitante = usuario or periodo.creado_por
        if solicitante is not None:
            from apps.approvals.models import SolicitudAprobacion
            from apps.approvals.services.business_service import ApprovalBusinessService

            ok_sol, error_sol, _status = ApprovalBusinessService.crear_solicitud(
                tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
                objeto_uuid=periodo.uuid,
                solicitante=solicitante,
            )
            if not ok_sol:
                raise ValidationError({"solicitud_aprobacion": error_sol})
        return periodo

    @staticmethod
    def _cerrar_solicitud_aprobacion_si_existe(
        periodo: PeriodoNomina, nuevo_estado: str, usuario, observacion: str = ""
    ):
        """Mismo patron best-effort que Requisiciones
        (_cerrar_solicitud_aprobacion_si_existe): si rechazar_revision() se
        llama directo (sin pasar por el Centro de Aprobaciones), la
        SolicitudAprobacion PENDIENTE no debe quedar huerfana."""
        try:
            from apps.approvals.models import SolicitudAprobacion, SolicitudAprobacionHistorial
            from apps.approvals.services.crud_service import SolicitudAprobacionCRUDService

            solicitud = (
                SolicitudAprobacion.objects.select_for_update()
                .filter(
                    tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
                    objeto_uuid=periodo.uuid,
                    estado=SolicitudAprobacion.Estado.PENDIENTE,
                )
                .first()
            )
            if solicitud:
                SolicitudAprobacionCRUDService.cambiar_estado(
                    solicitud,
                    SolicitudAprobacion.Estado.DEVUELTA_CORRECCION,
                    evento=SolicitudAprobacionHistorial.Evento.DEVUELTA_CORRECCION,
                    usuario=usuario,
                    observacion=observacion,
                )
        except Exception:
            logger.warning(
                "[PeriodoNominaBS] No se pudo cerrar la SolicitudAprobacion del periodo id=%s",
                periodo.id,
                exc_info=True,
            )

    @staticmethod
    @transaction.atomic
    def rechazar_revision(
        periodo: PeriodoNomina, usuario=None, observacion: str = ""
    ) -> PeriodoNomina:
        """Devuelve el periodo a PRELIQUIDADO para permitir corregir devengos
        puntuales (anular + recrear) antes de re-enviar a revision. Cierra
        su propia SolicitudAprobacion PENDIENTE si existe (best-effort,
        mismo criterio que Requisiciones) -- alcanzable tanto directo como
        via el Centro de Aprobaciones (aplicar_rechazo_desde_centro())."""
        if periodo.estado != "EN_REVISION":
            raise ValidationError(
                {
                    "estado": f'Solo se puede rechazar la revision de un periodo "En revision" '
                    f'(estado actual: "{periodo.get_estado_display()}").'
                }
            )
        PeriodoNominaBusinessService._validar_transicion(periodo, "PRELIQUIDADO")
        periodo = PeriodoNominaCRUDService.actualizar_estado(periodo, "PRELIQUIDADO")
        PeriodoNominaBusinessService._cerrar_solicitud_aprobacion_si_existe(
            periodo, "PRELIQUIDADO", usuario, observacion
        )
        return periodo

    @staticmethod
    @transaction.atomic
    def aprobar_periodo(periodo: PeriodoNomina, aprobado_por) -> PeriodoNomina:
        """
        FASE 10 de la mision: separar calcular de aprobar.

        CORRECCION LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md):
        este metodo de bajo nivel sigue existiendo (lo usa
        aplicar_aprobacion_desde_centro()) pero el endpoint publico
        `/aprobar/` ya NO lo llama directo -- debe pasar por el Centro de
        Aprobaciones (ver api/viewsets.py). Backend valida SIEMPRE (no
        confia solo en la UI).
        """
        PeriodoNominaBusinessService._validar_transicion(periodo, "APROBADO")
        return PeriodoNominaCRUDService.actualizar_estado(
            periodo,
            "APROBADO",
            aprobado_por=aprobado_por,
            fecha_aprobacion=timezone.now(),
        )

    @staticmethod
    @transaction.atomic
    def aplicar_aprobacion_desde_centro(periodo_uuid: str, usuario=None, observacion: str = ""):
        """UNICO camino real a APROBADO -- invocado por
        ApprovalBusinessService.aprobar() via el registry."""
        periodo = PeriodoNomina.objects.select_for_update().filter(uuid=periodo_uuid).first()
        if not periodo:
            return (
                False,
                {"error": "periodo_no_encontrado", "message": "El periodo de nomina no existe."},
                404,
            )
        if periodo.estado == "APROBADO":
            return True, periodo, 200
        try:
            periodo = PeriodoNominaBusinessService.aprobar_periodo(periodo, aprobado_por=usuario)
            return True, periodo, 200
        except ValidationError as e:
            return False, e.detail if hasattr(e, "detail") else {"detail": str(e)}, 400

    @staticmethod
    @transaction.atomic
    def aplicar_rechazo_desde_centro(periodo_uuid: str, usuario=None, motivo: str = ""):
        """Devolucion para correccion desde el Centro de Aprobaciones --
        reutiliza rechazar_revision() (EN_REVISION -> PRELIQUIDADO), nunca
        duplica esa logica."""
        periodo = PeriodoNomina.objects.select_for_update().filter(uuid=periodo_uuid).first()
        if not periodo:
            return (
                False,
                {"error": "periodo_no_encontrado", "message": "El periodo de nomina no existe."},
                404,
            )
        if periodo.estado != "EN_REVISION":
            return True, periodo, 200
        try:
            periodo = PeriodoNominaBusinessService.rechazar_revision(
                periodo, usuario=usuario, observacion=motivo
            )
            return True, periodo, 200
        except ValidationError as e:
            return False, e.detail if hasattr(e, "detail") else {"detail": str(e)}, 400

    @staticmethod
    @transaction.atomic
    def marcar_pagado(periodo: PeriodoNomina, pagado_por, fecha_pago_real=None) -> PeriodoNomina:
        """
        SUPUESTO DOCUMENTADO (NOMINA_BASELINE.md §4): no existe integracion
        real con Bancos para nomina hoy. Este metodo es un registro MANUAL
        del hecho "se pago" -- no ejecuta ninguna transferencia ni valida
        contra un saldo bancario real. Ver FASE 12/13 de la mision para el
        trabajo pendiente de integracion real, documentado como gap, no
        fabricado aqui.
        """
        PeriodoNominaBusinessService._validar_transicion(periodo, "PAGADO")
        return PeriodoNominaCRUDService.actualizar_estado(
            periodo,
            "PAGADO",
            pagado_por=pagado_por,
            fecha_pago_real=fecha_pago_real or timezone.localdate(),
        )

    @staticmethod
    @transaction.atomic
    def cerrar_periodo(periodo: PeriodoNomina) -> PeriodoNomina:
        """
        mision auditoria nomina FASE 15 (2026-09-10): "No permitir CERRAR si
        hay empleados pendientes." Antes de esta correccion, cerrar_periodo()
        solo validaba la transicion de estado (PAGADO->CERRADO) -- un periodo
        con empleados elegibles que nunca llegaron a tener un Devengo (por
        fallidos en la preliquidacion, o por altas posteriores a esa
        preliquidacion) podia cerrarse igual, congelandolo sin que jamas se
        les pagara. enviar_a_revision()/aprobar()/marcar_pagado() se dejan
        SIN este bloqueo -- ese comportamiento (avanzar con preliquidacion
        parcial) fue una decision de diseño ya documentada y justificada en
        NOMINA_FLUJO_EMPRESARIAL.md §3; el conteo de 'pendientes' ya es
        visible en esas pantallas via PeriodoNominaSelector.get_resumen()
        para revision humana, sin bloquear las transiciones intermedias.
        """
        PeriodoNominaBusinessService._validar_transicion(periodo, "CERRADO")

        pendientes = EmpleadoSelector.get_empleados_pendientes_para_periodo(periodo)
        if pendientes.exists():
            # BUG REAL de mensaje (certificacion E2E DEUDA-31, 2026-10-09,
            # confirmado en vivo): CERRADO solo es alcanzable desde PAGADO
            # (unica entrada en TRANSICIONES_VALIDAS), y _validar_transicion()
            # de arriba ya lo exige -- este error SIEMPRE dispara con el
            # periodo ya en PAGADO. El mensaje anterior ("Preliquide o
            # registre su nomina...") ofrecia una opcion imposible:
            # DevengoSerializer.validate() rechaza explicitamente registrar
            # nomina en un periodo PAGADO ("No se pueden registrar
            # liquidaciones en un periodo en estado PAGADO"). La UNICA salida
            # real hoy es retirar al empleado (lo saca de "elegibles" via
            # EmpleadoSelector.get_empleados_pendientes_para_periodo(), que
            # filtra estado=ACTIVO) o resolver sus pendientes ANTES de pagar
            # el periodo en el siguiente ciclo -- no se inventa aqui una
            # tercera salida (ej. reabrir PAGADO) que no existe en el modelo.
            nombres = [f"{e.nombre_completo} ({e.numero_documento})" for e in pendientes[:10]]
            raise ValidationError(
                {
                    "periodo": (
                        f"No se puede cerrar el periodo: {pendientes.count()} empleado(s) "
                        f"elegible(s) nunca tuvieron nomina liquidada en este periodo. El "
                        f"periodo ya esta PAGADO, por lo que no se le pueden registrar "
                        f"liquidaciones nuevas -- retire a estos empleados si ya no "
                        f"corresponden a este periodo, o resuelva sus pendientes ANTES de "
                        f"marcar el periodo como pagado en futuros ciclos."
                    ),
                    "pendientes": nombres,
                }
            )

        return PeriodoNominaCRUDService.actualizar_estado(periodo, "CERRADO")

    @staticmethod
    @transaction.atomic
    def anular_periodo(periodo: PeriodoNomina) -> PeriodoNomina:
        """Anula el periodo Y, en cascada, todos sus devengos activos (misma
        semantica de anulacion ya usada por DevengoBusinessService.anular_devengo
        -- nunca hard-delete, mismo principio de inmutabilidad/trazabilidad)."""
        PeriodoNominaBusinessService._validar_transicion(periodo, "ANULADO")
        for devengo in periodo.devengos.filter(anulado=False):
            DevengoBusinessService.anular_devengo(devengo)
        _cancelar_solicitudes_pendientes(periodo.uuid, "El periodo fue anulado.")
        return PeriodoNominaCRUDService.actualizar_estado(periodo, "ANULADO")

    @staticmethod
    @transaction.atomic
    def eliminar_periodo_inactivo(periodo: PeriodoNomina) -> None:
        """Borra un periodo inactivo (ANULADO) con sus devengos, que la anulacion ya dejo anulados.

        Solo el ADMIN llega aqui (viewset). Tambien se borra un periodo ABIERTO sin devengos (un
        error de captura que aun no tiene nada). Un periodo que alguna vez fue evidencia no se
        borra: si Contabilidad ya registro un asiento de alguno de sus devengos o la DIAN acepto su
        documento electronico, el periodo queda como historial anulado.
        """
        vacio_abierto = periodo.estado == "ABIERTO" and not periodo.devengos.exists()
        if periodo.estado != "ANULADO" and not vacio_abierto:
            raise ValidationError(
                {
                    "estado": f'El periodo esta "{periodo.get_estado_display()}": solo se elimina un '
                    "periodo inactivo (anulado) o uno abierto sin nominas. Anulelo primero si ya no "
                    "se va a usar."
                }
            )
        from apps.contabilidad.models import AsientoContable
        from apps.empleados.models import TransmisionNominaDIAN

        devengos = list(periodo.devengos.all())
        ids = [d.id for d in devengos]
        if any(not d.anulado for d in devengos):
            raise ValidationError(
                {"devengos": "El periodo tiene nominas sin anular: no se puede eliminar."}
            )
        if AsientoContable.objects.filter(
            documento_origen_app="empleados",
            documento_origen_modelo="Devengo",
            documento_origen_id__in=ids,
        ).exists():
            raise ValidationError(
                {
                    "asiento": "Contabilidad ya registro un asiento de este periodo: "
                    "queda como historial anulado."
                }
            )
        if TransmisionNominaDIAN.objects.filter(
            devengo_id__in=ids, estado_dian="ACEPTADO"
        ).exists():
            raise ValidationError(
                {"transmision": "La DIAN acepto un documento electronico de este periodo."}
            )

        _cancelar_solicitudes_pendientes(periodo.uuid, "El periodo fue eliminado.")
        for devengo in devengos:
            DevengoCRUDService.eliminar_devengo(devengo)
        logger.info(
            "[PeriodoNomina] Eliminado periodo inactivo %s (%s devengos)", periodo.uuid, len(ids)
        )
        periodo.delete()

    @staticmethod
    @transaction.atomic
    def bloquear_periodo(periodo: PeriodoNomina) -> PeriodoNomina:
        """Pausa reversible -- guarda el estado previo en observaciones para
        que desbloquear_periodo() pueda restaurarlo sin exigir que el
        llamador lo recuerde (sin agregar un campo nuevo solo para esto)."""
        PeriodoNominaBusinessService._validar_transicion(periodo, "BLOQUEADO")
        estado_previo = periodo.estado
        periodo.observaciones = (
            periodo.observaciones or ""
        ) + f"\n[BLOQUEADO desde {estado_previo} en {timezone.now().isoformat()}]"
        periodo.save(update_fields=["observaciones"])
        return PeriodoNominaCRUDService.actualizar_estado(periodo, "BLOQUEADO")

    @staticmethod
    @transaction.atomic
    def desbloquear_periodo(periodo: PeriodoNomina, estado_destino: str) -> PeriodoNomina:
        if periodo.estado != "BLOQUEADO":
            raise ValidationError({"estado": "El periodo no esta bloqueado."})
        if estado_destino not in {"ABIERTO", "PRELIQUIDADO", "EN_REVISION", "APROBADO"}:
            raise ValidationError(
                {"estado_destino": f"Destino de desbloqueo invalido: {estado_destino}."}
            )
        return PeriodoNominaCRUDService.actualizar_estado(periodo, estado_destino)


class NominaCalculationService:
    """Calculos de nomina segun normativa colombiana."""

    # ---------------------------------------------------------------
    # Aportes A CARGO DEL EMPLEADOR (mision "Periodos de Nomina" seccion
    # 15-19, 2026-09-11) -- SSoT separada de las deducciones al empleado
    # (4%+4% ya aplicadas en calcular_liquidacion()). Tarifas oficiales:
    # EPS/pension patronal (art. 204 Ley 100/1993 y art. 20 Ley 100/1993),
    # parafiscales (Ley 21/1982, Ley 89/1988), ARL por clase de riesgo
    # (Decreto 1607/2002, valores minimos de tabla).
    # ---------------------------------------------------------------
    EPS_PATRONAL_PCT = Decimal("0.085")
    PENSION_PATRONAL_PCT = Decimal("0.12")
    CAJA_COMPENSACION_PCT = Decimal("0.04")
    ICBF_PCT = Decimal("0.03")
    SENA_PCT = Decimal("0.02")
    ARL_PATRONAL_PCT_POR_RIESGO = {
        "I": Decimal("0.00522"),
        "II": Decimal("0.01044"),
        "III": Decimal("0.02436"),
        "IV": Decimal("0.04350"),
        "V": Decimal("0.06960"),
    }

    @staticmethod
    def ibc_por_dias(dias_laborados, reglas: ParametrosNormativos | None = None) -> Decimal:
        """IBC = salario minimo de la plantilla activa (por defecto `SMLMV_VIGENTE`) x dias / dias del mes."""
        reglas = reglas or parametros_activos()
        return reglas.dec("general", "smlmv") * (
            _to_decimal(dias_laborados) / reglas.dec("general", "dias_mes")
        )

    @staticmethod
    def calcular_aportes_patronales(
        ibc,
        tipo_contrato: str,
        nivel_riesgo_arl: str = "I",
        reglas: ParametrosNormativos | None = None,
    ) -> dict:
        """
        Aportes de seguridad social y parafiscales a cargo del EMPLEADOR
        sobre un IBC ya calculado por calcular_liquidacion() (mismo
        salario_base persistido en Devengo -- nunca recalcula el IBC).

        SUPUESTOS DOCUMENTADOS (no hay evidencia normativa que sustente algo
        distinto en el dominio actual -- ver DEUDA-30, AUDITORIA_FLUJO_EMPLEADOS.md):
        - PRESTACION: el "empleador" no cotiza (contrato civil, el
          contratista cotiza como independiente) -- retorna todo en cero,
          mismo criterio que las deducciones de empleado.
        - ARL usa el valor MINIMO de tabla por clase de riesgo (Decreto
          1607/2002) -- la tarifa real negociada con la ARL puede variar
          dentro del rango min-max autorizado por clase; sin ese dato
          contractual en el sistema se usa el minimo legal, nunca inventado.
        - NO aplica la exoneracion de aportes ICBF/SENA (Ley 1607/2012 art.
          25) -- depende del regimen tributario de la empresa, dato que hoy
          no existe en el modelo Empresa. Se calcula el aporte COMPLETO
          como cota superior conservadora del costo real, documentado como
          deuda tecnica (DEUDA-30), no como bug.
        """
        ibc = _to_decimal(ibc)
        ceros = {
            "eps_patronal": Decimal("0.00"),
            "pension_patronal": Decimal("0.00"),
            "arl_patronal": Decimal("0.00"),
            "caja_compensacion": Decimal("0.00"),
            "icbf": Decimal("0.00"),
            "sena": Decimal("0.00"),
            "total_aportes_patronales": Decimal("0.00"),
        }
        reglas = reglas or parametros_activos(tipo_contrato)
        # La plantilla del tipo de contrato dice si la empresa cotiza (p. ej. prestacion de servicios:
        # el contratista paga toda su PILA).
        if not reglas.flag("naturaleza", "pila_empleador") or ibc <= Decimal("0"):
            return ceros

        eps_patronal = ibc * reglas.pct("pila", "eps_patronal_pct")
        pension_patronal = ibc * reglas.pct("pila", "pension_patronal_pct")
        arl_patronal = ibc * reglas.arl(nivel_riesgo_arl)
        caja_compensacion = ibc * reglas.pct("pila", "caja_pct")
        icbf = ibc * reglas.pct("pila", "icbf_pct")
        sena = ibc * reglas.pct("pila", "sena_pct")
        total = eps_patronal + pension_patronal + arl_patronal + caja_compensacion + icbf + sena

        def _q(v):
            return v.quantize(MONEY_Q, rounding=ROUND_HALF_UP)

        return {
            "eps_patronal": _q(eps_patronal),
            "pension_patronal": _q(pension_patronal),
            "arl_patronal": _q(arl_patronal),
            "caja_compensacion": _q(caja_compensacion),
            "icbf": _q(icbf),
            "sena": _q(sena),
            "total_aportes_patronales": _q(total),
        }

    @staticmethod
    def calcular_liquidacion(
        contrato: Contrato,
        dias_laborados,
        horas_trabajadas=None,
        otros_devengos=0,
        prestamos=0,
        descuentos_operativos=0,
        horas_extras_diurnas=0,
        horas_extras_nocturnas=0,
        recargo_nocturno_horas=0,
        recargo_festivo_horas=0,
        reglas: ParametrosNormativos | None = None,
    ) -> dict:
        """
        Calcula liquidacion de nomina segun normativa colombiana.
        Base: Ley 2101 de 2021 — jornada 42h/semana vigente desde 2026
        (_HORAS_MENSUALES = 200 = 42h x 4.76 semanas/mes, practica laboral colombiana).
        """
        # Validaciones

        if contrato.estado != "ACTIVO" or not contrato.activo:
            raise ValueError("No se puede calcular nomina para un contrato inactivo")

        # Reglas normativas: la plantilla activa del tipo de contrato (o la general).
        reglas = reglas or parametros_activos(contrato.tipo, contrato)
        dias_mes = reglas.dec("general", "dias_mes")
        horas_mes = reglas.dec("general", "horas_mes")

        # ---------------------------------------------------------------
        # SANITIZACIÓN DE ENTRADAS — Fase 1: todos a Decimal seguro
        # _to_decimal() usa str(value) como puente: evita float trap.
        # allow_negative=False garantiza que ninguna hora/descuento sea < 0.
        # ---------------------------------------------------------------
        try:
            dias_laborados = _to_decimal(dias_laborados)
        except Exception:
            raise ValueError("Los dias laborados deben ser un numero valido") from None

        if dias_laborados < Decimal("0.5") or dias_laborados > Decimal("31"):
            raise ValueError("Los dias laborados deben estar entre 0.5 y 31")

        # Salario y auxilio vienen de DecimalField — igual pasan por _to_decimal
        # para homogeneizar el tipo y proteger contra None inesperado.
        salario_mensual = _to_decimal(contrato.salario_mensual)
        auxilio_mensual = _to_decimal(contrato.auxilio_transporte)

        # GUARDIA FASE 2: salario_mensual nunca debe ser 0 para evitar cálculos absurdos.
        # El modelo ya tiene MinValueValidator(0.01), pero defensa en profundidad.
        if salario_mensual <= Decimal("0"):
            raise ValidationError({"salario_mensual": "El salario mensual debe ser mayor a cero."})

        # Parámetros opcionales: horas y descuentos deben ser >= 0
        h_extra_diurnas = _to_decimal(horas_extras_diurnas)
        h_extra_nocturnas = _to_decimal(horas_extras_nocturnas)
        h_rec_nocturno = _to_decimal(recargo_nocturno_horas)
        h_rec_festivo = _to_decimal(recargo_festivo_horas)
        otros = _to_decimal(otros_devengos)
        p_prestamos = _to_decimal(prestamos)
        p_descuentos = _to_decimal(descuentos_operativos)

        # ---------------------------------------------------------------
        # TOPES DE HORAS EXTRAS — FASE 4: prevenir ingresos absurdos
        # CST art. 168: max 2h extras/día → ~62h/mes en la práctica.
        # Aplicamos 80h/tipo como tope generoso que atrapa errores de
        # digitación (ej. "800" en vez de "8").
        # ---------------------------------------------------------------
        _MAX_HE_POR_TIPO = Decimal("80")
        _MAX_HE_TOTAL = Decimal("200")  # No más de un mes completo en H.E.

        _he_map = {
            "horas_extras_diurnas": h_extra_diurnas,
            "horas_extras_nocturnas": h_extra_nocturnas,
            "recargo_nocturno_horas": h_rec_nocturno,
            "recargo_festivo_horas": h_rec_festivo,
        }
        for campo_he, val_he in _he_map.items():
            if val_he > _MAX_HE_POR_TIPO:
                raise ValidationError(
                    {
                        campo_he: (
                            f"Las horas ingresadas ({val_he}h) superan el tope por tipo "
                            f"({_MAX_HE_POR_TIPO}h). Verifique el valor."
                        )
                    }
                )

        total_he = h_extra_diurnas + h_extra_nocturnas + h_rec_nocturno + h_rec_festivo
        if total_he > _MAX_HE_TOTAL:
            raise ValidationError(
                {
                    "horas_extras": (
                        f"El total de horas extras y recargos ({total_he}h) supera el "
                        f"maximo permitido de {_MAX_HE_TOTAL}h por periodo."
                    )
                }
            )

        # VALOR HORA BASE — SSoT para salario proporcional por horas Y para H.E.
        # Ley 2101/2021: base mensual = 200 horas (jornada semanal 42h × 4.76 sem/mes ≈ 200h)
        # _HORAS_MENSUALES = 200 (constante, nunca cero → sin riesgo de ZeroDivisionError)
        valor_hora_base = salario_mensual / horas_mes

        # 1. SALARIO BASE PROPORCIONAL
        # Modo horas: aplica cuando se registran horas efectivas (ej. contratos part-time)
        # Modo días: base comercial 30 días/mes (norma general Colombia)
        # _DIAS_MENSUALES = 30 (constante, nunca cero → sin riesgo de ZeroDivisionError)
        h_trabajadas = (
            _to_decimal(horas_trabajadas) if horas_trabajadas is not None else Decimal("0")
        )

        # TOPE: horas_trabajadas no puede superar la jornada mensual legal
        if h_trabajadas > horas_mes:
            raise ValidationError(
                {
                    "horas_trabajadas": (
                        f"Las horas trabajadas ({h_trabajadas}h) superan la jornada mensual "
                        f"maxima de {horas_mes}h (Ley 2101/2021)."
                    )
                }
            )

        if h_trabajadas > Decimal("0"):
            salario_base = valor_hora_base * h_trabajadas
        else:
            salario_base = salario_mensual * (dias_laborados / dias_mes)

        # 2. AUXILIO DE TRANSPORTE
        # Normativa: contratos PRESTACION no tienen auxilio (art. 2 Ley 1393/2010); la plantilla del
        # tipo de contrato dice si lo paga. Se fuerza a 0 para blindar el cálculo del IBC.
        if not reglas.flag("naturaleza", "auxilio_transporte") or auxilio_mensual <= Decimal("0"):
            auxilio_transporte = Decimal("0")
        else:
            auxilio_transporte = auxilio_mensual * (dias_laborados / dias_mes)

        # 3. IBC (Ingreso Base de Cotizacion)
        # Normativa: el auxilio de transporte NO integra salario ni hace parte del IBC.
        # (art. 30 Ley 100/1993 — excluido expresamente)
        # Decision del usuario (2026-10-28): la base de los aportes es el salario minimo vigente
        # (settings.SMLMV_VIGENTE) proporcional a los dias, no el salario pactado ni el rodamiento.
        ibc = NominaCalculationService.ibc_por_dias(dias_laborados, reglas)

        # 4. DEDUCCIONES DE LEY (empleado: 4% salud + 4% pensión sobre IBC)
        # Solo si la plantilla manda que la empresa liquide la PILA (la prestacion de servicios no).
        salud_empleado = Decimal("0")
        pension_empleado = Decimal("0")
        if reglas.flag("naturaleza", "pila_empleador"):
            salud_empleado = ibc * reglas.pct("pila", "salud_empleado_pct")  # art. 204 Ley 100/1993
            pension_empleado = ibc * reglas.pct(
                "pila", "pension_empleado_pct"
            )  # art. 20 Ley 100/1993

        # 5. HORAS EXTRAS Y RECARGOS (Decreto 2663/1950 — arts. 168, 170, 179 CST)
        # valor_hora_base ya calculado arriba (SSoT, sin recalcular).
        # Factores (sobre valor_hora_base):
        #   H.E. Diurna    × 1.25  (+25% art. 168 CST)
        #   H.E. Nocturna  × 1.75  (+75% art. 168 CST)
        #   Rec. Nocturno  × 0.35  (+35% extra sobre hora ordinaria, art. 168 CST)
        #   Rec. Festivo   × 1.75  (política empresa — homologado a H.E. nocturna)
        valor_horas_extras = (
            h_extra_diurnas * reglas.dec("recargos", "he_diurna")
            + h_extra_nocturnas * reglas.dec("recargos", "he_nocturna")
            + h_rec_nocturno * reglas.dec("recargos", "rec_nocturno")
            + h_rec_festivo * reglas.dec("recargos", "rec_festivo")
        ) * valor_hora_base
        if not reglas.flag("naturaleza", "recargos_extras"):
            valor_horas_extras = Decimal("0")

        # 6. NETO A PAGAR
        devengos = salario_base + auxilio_transporte + valor_horas_extras + otros
        deducciones = salud_empleado + pension_empleado + p_prestamos + p_descuentos
        neto_pagar = devengos - deducciones

        # FASE 4: neto negativo es un error de negocio, no solo una advertencia.
        # El operador debe ajustar descuentos o registrar descuentos parciales
        # en varios periodos antes de que el sistema persista datos incoherentes.
        if neto_pagar < Decimal("0"):
            raise ValidationError(
                {
                    "neto_pagar": (
                        f"El neto a pagar no puede ser negativo "
                        f"(devengos: {devengos.quantize(MONEY_Q)}, "
                        f"deducciones: {deducciones.quantize(MONEY_Q)}). "
                        f"Reduzca los descuentos o distribuya en varios periodos."
                    )
                }
            )

        # Cuantizar SOLO en el retorno (no en intermedios para no acumular error de redondeo)
        return {
            "salario_base": str(salario_base.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
            "auxilio_transporte": str(auxilio_transporte.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
            "ibc": str(ibc.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
            "valor_horas_extras": str(valor_horas_extras.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
            "salud_empleado": str(salud_empleado.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
            "pension_empleado": str(pension_empleado.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
            "neto_pagar": str(neto_pagar.quantize(MONEY_Q, rounding=ROUND_HALF_UP)),
        }

    @staticmethod
    def calcular_dias_360(fecha_inicio, fecha_fin):
        """
        Calcula dias entre dos fechas usando base comercial 30/360 (metodo europeo).
        Regla: d1=31 y d2=31 siempre se ajustan a 30, sin condicion sobre el otro.
        Inclusivo: cuenta ambos extremos (+1).
        Base legal: practica comercial colombiana para liquidacion de prestaciones sociales.
        """
        y1, m1, d1 = fecha_inicio.year, fecha_inicio.month, fecha_inicio.day
        y2, m2, d2 = fecha_fin.year, fecha_fin.month, fecha_fin.day

        if d1 == 31:
            d1 = 30
        if d2 == 31:
            d2 = 30  # Siempre, sin condicion sobre d1 — estandar 30/360 europeo

        dias = (y2 - y1) * 360 + (m2 - m1) * 30 + (d2 - d1) + 1
        return max(0, dias)

    @staticmethod
    def calcular_liquidacion_prestaciones(
        contrato: Contrato,
        tipo_liquidacion: str,
        fecha_corte,
        dias_salario_pendiente=0,
        indemnizacion=0,
        opciones: dict | None = None,
    ) -> dict:
        """
        Calcula liquidacion de prestaciones sociales (Primas, Cesantias, Intereses, Vacaciones)
        y liquidacion definitiva. `opciones` pasa a LiquidacionFormalService los datos de la hoja
        oficial (cortes por prestacion, promedio variable, horas extras, vacaciones tomadas...).
        """
        from datetime import date

        from django.utils.dateparse import parse_date

        if isinstance(fecha_corte, str):
            parsed = parse_date(fecha_corte)
            fecha_corte = parsed if parsed else date.today()
        elif isinstance(fecha_corte, datetime):
            fecha_corte = fecha_corte.date()

        # Validar que el empleado tenga al menos una nomina (Devengo) activa (no anulada)
        if not Devengo.objects.filter(contrato=contrato, anulado=False).exists():
            raise ValidationError(
                "No es posible liquidar a un empleado que no tiene nominas activas registradas en el sistema."
            )

        opciones = dict(opciones or {})
        plantilla, reglas = resolver(opciones.pop("plantilla_uuid", None), contrato.tipo, contrato)
        # Que prestaciones causa este contrato lo dice su plantilla (naturaleza del contrato).
        causa = {c: reglas.flag("naturaleza", c) for c in ("prima", "cesantias", "vacaciones")}

        parcial = tipo_liquidacion in CONCEPTOS_POR_TIPO
        if parcial:
            # Las liquidaciones parciales (prima, cesantias, vacaciones) se hacen por empleado
            # mientras su contrato siga vigente.
            pedidos = {"intereses": "cesantias"}
            for concepto in CONCEPTOS_POR_TIPO[tipo_liquidacion]:
                if not causa[pedidos.get(concepto, concepto)]:
                    if not any(causa.values()):
                        raise ValidationError(
                            f"Un contrato de {contrato.get_tipo_display().lower()} no causa "
                            "prima, cesantías ni vacaciones "
                            f"(plantilla «{plantilla.nombre if plantilla else 'por defecto'}»)."
                        )
                    raise ValidationError(
                        f"Un contrato de {contrato.get_tipo_display().lower()} no causa "
                        f"{_NOMBRE_CONCEPTO_PARCIAL[tipo_liquidacion]} "
                        f"(plantilla «{plantilla.nombre if plantilla else 'por defecto'}»)."
                    )
            if contrato.fecha_fin and fecha_corte > contrato.fecha_fin:
                raise ValidationError(
                    f"La fecha de corte es posterior a la terminación del contrato "
                    f"({contrato.fecha_fin:%d-%m-%Y})."
                )

        # Si la plantilla no causa ninguna prestacion (p. ej. honorarios), todo va en cero.
        if not any(causa.values()):
            return {
                "dias_primas": 0,
                "dias_cesantias": 0,
                "dias_intereses": 0,
                "dias_vacaciones": 0,
                "valor_primas": Decimal("0.00"),
                "valor_cesantias": Decimal("0.00"),
                "valor_intereses": Decimal("0.00"),
                "valor_vacaciones": Decimal("0.00"),
                "total_prestaciones": Decimal("0.00"),
                "dias_salario_pendiente": 0,
                "salario_pendiente": Decimal("0.00"),
                "indemnizacion": Decimal("0.00"),
                "prestamos_deducidos": Decimal("0.00"),
                "total_neto": Decimal("0.00"),
                "fecha_inicio_contrato": contrato.fecha_inicio.strftime("%Y-%m-%d"),
                "fecha_corte": fecha_corte.strftime("%Y-%m-%d"),
                "fecha_inicio_primas": contrato.fecha_inicio.strftime("%Y-%m-%d"),
                "fecha_inicio_cesantias": contrato.fecha_inicio.strftime("%Y-%m-%d"),
                "fecha_inicio_vacaciones": contrato.fecha_inicio.strftime("%Y-%m-%d"),
                "plantilla": snapshot(plantilla, reglas),
            }

        # El calculo vive en LiquidacionFormalService (SSoT de la hoja oficial de liquidacion).

        opciones.setdefault("cortes_previos", NominaCalculationService.cortes_liquidados(contrato))
        prestamos = (
            Decimal(str(contrato.prestamos_empresa or "0.00"))
            if tipo_liquidacion == "LIQUIDACION_DEFINITIVA"
            else Decimal("0.00")
        )
        try:
            f = LiquidacionFormalService.calcular(
                fecha_inicio=contrato.fecha_inicio,
                fecha_terminacion=fecha_corte,
                sueldo_basico=opciones.pop("sueldo_basico", contrato.salario_mensual),
                auxilio_transporte=opciones.pop("auxilio_transporte", contrato.auxilio_transporte),
                tipo_liquidacion=tipo_liquidacion,
                dias_salario_pendientes=dias_salario_pendiente,
                indemnizacion=indemnizacion,
                otras_deducciones=prestamos,
                parametros=reglas,
                conceptos_causados=causa,
                **opciones,
            )
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)}) from None
        total_prestaciones = (
            f["valor_prima"]
            + f["valor_cesantias"]
            + f["valor_intereses_cesantias"]
            + f["valor_vacaciones"]
        )
        return {
            "dias_primas": f["dias_prima"],
            "dias_cesantias": f["dias_cesantias"],
            "dias_intereses": f["dias_intereses"],
            "dias_vacaciones": f["dias_vacaciones"],
            "valor_primas": f["valor_prima"],
            "valor_cesantias": f["valor_cesantias"],
            "valor_intereses": f["valor_intereses_cesantias"],
            "valor_vacaciones": f["valor_vacaciones"],
            "total_prestaciones": total_prestaciones,
            "dias_salario_pendiente": f["dias_salario_pendientes"],
            "salario_pendiente": f["salario_pendiente"],
            "indemnizacion": f["indemnizacion"],
            "prestamos_deducidos": f["otras_deducciones"],
            "total_neto": f["valor_liquidacion"],
            "fecha_inicio_contrato": contrato.fecha_inicio.strftime("%Y-%m-%d"),
            "fecha_corte": fecha_corte.strftime("%Y-%m-%d"),
            "fecha_inicio_primas": _iso(f["fecha_corte_prima"]),
            "fecha_inicio_cesantias": _iso(f["fecha_corte_cesantias"]),
            "fecha_inicio_vacaciones": _iso(f["fecha_corte_vacaciones"]),
            "formal": f,
            "plantilla": snapshot(plantilla, reglas),
        }

    @staticmethod
    def cortes_liquidados(contrato: Contrato) -> dict:
        """Ultima fecha ya liquidada de cada prestacion del contrato (prima, cesantias, vacaciones).

        Una liquidacion nueva empieza el dia siguiente, asi no se paga dos veces el mismo periodo.
        Las filas anteriores a la hoja oficial (sin dias por concepto) cuentan por su tipo y su
        fecha de corte.
        """
        ultimos: dict = {}

        def anotar(clave, fecha):
            if fecha and (clave not in ultimos or fecha > ultimos[clave]):
                ultimos[clave] = fecha

        filas = LiquidacionPrestacion.objects.filter(contrato=contrato).values(
            "tipo_liquidacion",
            "fecha_corte",
            "fecha_terminacion",
            "dias_prima",
            "dias_cesantias",
            "dias_vacaciones",
        )
        for fila in filas:
            fin = fila["fecha_terminacion"] or fila["fecha_corte"]
            antigua = fila["fecha_terminacion"] is None
            tipo = fila["tipo_liquidacion"]
            definitiva = tipo == "LIQUIDACION_DEFINITIVA"
            if fila["dias_prima"] or (antigua and (definitiva or tipo == "PRIMA_SERVICIOS")):
                anotar("prima", fin)
            if fila["dias_cesantias"] or (antigua and (definitiva or tipo == "CESANTIAS")):
                anotar("cesantias", fin)
            if fila["dias_vacaciones"] or (antigua and (definitiva or tipo == "VACACIONES")):
                anotar("vacaciones", fin)
        return ultimos

    # Motivos que NO generan indemnizacion por despido (CST art. 64): la ley
    # solo indemniza la terminacion UNILATERAL del empleador SIN justa causa.
    MOTIVOS_SIN_INDEMNIZACION_DESPIDO = {
        "RENUNCIA",
        "MUTUO_ACUERDO",
        "VENCIMIENTO_TERMINO",
        "TERMINACION_OBRA",
        "JUSTA_CAUSA",
        "MUERTE",
        "OTRO",
    }

    @staticmethod
    def calcular_indemnizacion_despido(
        contrato: Contrato,
        fecha_retiro,
        motivo_retiro: str,
        reglas: ParametrosNormativos | None = None,
    ) -> dict:
        """
        Indemnizacion por terminacion unilateral del contrato SIN JUSTA CAUSA
        por parte del empleador (CST art. 64, modificado por Ley 789/2002
        art. 28). Mision auditoria nomina FASE 21 (2026-09-10): "no asumir
        automaticamente indemnizacion. Determinarla segun tipo contrato,
        motivo, causal, regla legal aplicable. Mostrar la explicacion del
        calculo" -- de ahi que el dict de retorno siempre incluya
        'aplica' y 'explicacion', no solo el monto.

        SUPUESTOS DOCUMENTADOS (Regla Critica de la mision: no inventar sin
        evidencia normativa):
        - Solo motivo_retiro == 'SIN_JUSTA_CAUSA' genera esta indemnizacion.
          Los demas motivos (renuncia, mutuo acuerdo, vencimiento normal del
          plazo, terminacion normal de obra, justa causa, muerte) retornan
          monto 0 con la explicacion de por que no aplica.
        - Base salarial: solo salario_mensual del contrato (SIN auxilio de
          transporte -- jurisprudencia mayoritaria lo excluye de esta base
          por no ser factor salarial permanente).
        - "Años de servicio" se cuenta con calcular_dias_360() (misma
          convencion comercial 30/360 que el resto del motor de nomina,
          NO 365) para mantener una sola definicion de "año" en toda la app.
        - SMLMV: lee settings.SMLMV_VIGENTE (ver config/settings.py) -- un
          valor desactualizado sesga el umbral legal de 10 SMLMV.
        - PRESTACION: no aplica (es un contrato civil, no laboral bajo CST).
        - OBRA sin fecha_fin pactada: no es posible calcular "tiempo que
          falte para terminar la obra" sin un dato inventado -- retorna 0
          con explicacion pidiendo fecha_fin o ajuste manual.
        """
        reglas = reglas or parametros_activos(contrato.tipo, contrato)
        base = {
            "aplica": False,
            "dias": 0,
            "valor": Decimal("0.00"),
            "base_legal": "CST art. 64 (modificado por Ley 789/2002 art. 28)",
            "explicacion": "",
        }

        if motivo_retiro in NominaCalculationService.MOTIVOS_SIN_INDEMNIZACION_DESPIDO:
            base["explicacion"] = (
                f"Motivo de retiro '{motivo_retiro}' no genera indemnizacion por "
                f"despido: el CST art. 64 solo indemniza la terminacion unilateral "
                f"del contrato SIN JUSTA CAUSA por parte del empleador."
            )
            return base

        if motivo_retiro != "SIN_JUSTA_CAUSA":
            base["explicacion"] = (
                f"Motivo de retiro '{motivo_retiro}' no reconocido para calculo de indemnizacion."
            )
            return base

        if not reglas.flag("naturaleza", "indemnizacion"):
            base["explicacion"] = (
                "La plantilla de este contrato no causa indemnizacion por despido "
                "(p. ej. prestacion de servicios: contrato civil, no laboral bajo el CST)."
            )
            return base

        salario_basico = _to_decimal(contrato.salario_mensual)
        salario_diario = salario_basico / reglas.dec("general", "dias_mes")

        if contrato.tipo == "FIJO":
            if not contrato.fecha_fin or contrato.fecha_fin <= fecha_retiro:
                base["explicacion"] = (
                    "Contrato a Termino Fijo sin fecha_fin vigente posterior al "
                    "retiro: no hay tiempo restante que indemnizar."
                )
                return base
            dias = NominaCalculationService.calcular_dias_360(fecha_retiro, contrato.fecha_fin)
            valor = (dias * salario_diario).quantize(MONEY_Q, rounding=ROUND_HALF_UP)
            return {
                "aplica": True,
                "dias": dias,
                "valor": valor,
                "base_legal": base["base_legal"],
                "explicacion": (
                    f"Contrato a Termino Fijo, despido sin justa causa: se indemniza "
                    f"el tiempo que falta para el vencimiento pactado ({dias} dias "
                    f"hasta {contrato.fecha_fin}) a razon de salario diario "
                    f"({salario_diario.quantize(MONEY_Q)}) = {valor} COP."
                ),
            }

        if contrato.tipo == "OBRA":
            if not contrato.fecha_fin:
                base["explicacion"] = (
                    "Contrato de Obra o Labor sin fecha_fin pactada: no es posible "
                    'determinar el "tiempo que falte para terminar la obra" sin ese '
                    "dato. Ajuste manual requerido (ver desglose_conceptos)."
                )
                return base
            dias = max(
                NominaCalculationService.calcular_dias_360(fecha_retiro, contrato.fecha_fin),
                reglas.dec("indemnizacion", "obra_minimo_dias"),
            )
            valor = (dias * salario_diario).quantize(MONEY_Q, rounding=ROUND_HALF_UP)
            return {
                "aplica": True,
                "dias": dias,
                "valor": valor,
                "base_legal": base["base_legal"],
                "explicacion": (
                    f"Contrato de Obra o Labor, despido sin justa causa: se indemniza "
                    f"el tiempo que falta para terminar la obra (minimo legal 15 dias), "
                    f"{dias} dias a razon de salario diario "
                    f"({salario_diario.quantize(MONEY_Q)}) = {valor} COP."
                ),
            }

        # INDEF -- escala de Ley 789/2002 art. 28 segun umbral de 10 SMLMV.
        smlmv = reglas.dec("general", "smlmv")
        umbral = smlmv * reglas.dec("indemnizacion", "umbral_smlmv")
        dias_servicio = NominaCalculationService.calcular_dias_360(
            contrato.fecha_inicio, fecha_retiro
        )

        if salario_basico < umbral:
            dias_base = reglas.dec("indemnizacion", "indef_menor_dias_base")
            dias_adicional_por_anio = reglas.dec("indemnizacion", "indef_menor_dias_adicional")
        else:
            dias_base = reglas.dec("indemnizacion", "indef_mayor_dias_base")
            dias_adicional_por_anio = reglas.dec("indemnizacion", "indef_mayor_dias_adicional")

        if dias_servicio <= 360:
            dias = dias_base
        else:
            anios_adicionales = (Decimal(dias_servicio) - Decimal("360")) / Decimal("360")
            dias = dias_base + (anios_adicionales * dias_adicional_por_anio)

        valor = (dias * salario_diario).quantize(MONEY_Q, rounding=ROUND_HALF_UP)
        return {
            "aplica": True,
            "dias": float(dias.quantize(Decimal("0.01"))),
            "valor": valor,
            "base_legal": base["base_legal"],
            "explicacion": (
                f"Contrato a Termino Indefinido, despido sin justa causa. Salario "
                f"({salario_basico}) {'menor' if salario_basico < umbral else 'mayor o igual'} "
                f"a 10 SMLMV ({umbral}, SMLMV={smlmv}). {dias_servicio} dias de servicio "
                f"({dias_servicio / 360:.2f} años). Formula: {dias_base} dias primer año + "
                f"{dias_adicional_por_anio} dias/año adicional (prorrateado) = "
                f"{dias:.2f} dias x salario diario ({salario_diario.quantize(MONEY_Q)}) = {valor} COP."
            ),
        }
