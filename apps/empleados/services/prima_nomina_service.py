"""Prima de servicios dentro de la nomina del empleado.

La prima se calcula con `LiquidacionService` (plantilla + cambios manuales) y queda como una liquidacion de
tipo PRIMA_SERVICIOS. Aqui se suma a la nomina «por liquidar» del empleado: `Devengo.prima_servicios` y su
neto a pagar. Desde ese momento la prima se aprueba, se contabiliza y se paga CON la nomina (un solo asiento,
sin doble contabilizacion): la liquidacion queda enlazada (`LiquidacionPrestacion.devengo`) y no se paga sola.
"""

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from apps.core.formatting import formatear_cop
from apps.empleados.models import Contrato, Devengo, LiquidacionPrestacion
from apps.empleados.services.business_service import NominaCalculationService
from apps.empleados.services.liquidacion_formal import LiquidacionFormalService
from apps.empleados.services.liquidacion_service import LiquidacionService
from apps.empleados.services.plantilla_service import resolver

# Mientras el periodo siga abierto a cambios (antes de pasar a revision) la nomina admite la prima.
PERIODOS_EDITABLES = ("ABIERTO", "PRELIQUIDADO")


def _editable(devengo: Devengo) -> str | None:
    """Motivo por el que la nomina ya no admite cambios de prima, o None si se puede."""
    if devengo.anulado:
        return "La nómina está anulada."
    if devengo.estado_pago != "PENDIENTE":
        return "La nómina ya fue enviada a aprobación o pagada."
    if devengo.periodo_id and devengo.periodo.estado not in PERIODOS_EDITABLES:
        return f"El periodo {devengo.periodo.nombre} ya no admite cambios."
    return None


class PrimaNominaService:
    @staticmethod
    def nominas_disponibles(contrato):
        """Nominas del contrato donde todavia se puede sumar la prima (las «por liquidar»)."""
        return [
            d
            for d in Devengo.objects.filter(contrato=contrato, anulado=False)
            .select_related("periodo")
            .order_by("-fecha_pago", "-id")
            if _editable(d) is None
        ]

    @staticmethod
    @transaction.atomic
    def agregar(liquidacion: LiquidacionPrestacion, devengo: Devengo) -> Devengo:
        """Suma la prima a la nomina: sube `prima_servicios` y el neto, y enlaza la liquidacion."""
        liquidacion = LiquidacionPrestacion.objects.select_for_update().get(pk=liquidacion.pk)
        devengo = (
            Devengo.objects.select_for_update(of=("self",))
            .select_related("periodo")
            .get(pk=devengo.pk)
        )
        if liquidacion.tipo_liquidacion != "PRIMA_SERVICIOS":
            raise ValidationError(
                {"liquidacion": "Solo una prima de servicios se suma a la nómina."}
            )
        if liquidacion.estado != "PROYECTADO" or liquidacion.devengo_id:
            raise ValidationError(
                {"liquidacion": "Esta prima ya está pagada o ya va en una nómina."}
            )
        if liquidacion.contrato_id != devengo.contrato_id:
            raise ValidationError({"devengo": "La nómina es de otro contrato del empleado."})
        if motivo := _editable(devengo):
            raise ValidationError({"devengo": motivo})
        valor = liquidacion.valor_prima or liquidacion.valor_total
        devengo.prima_servicios += valor
        devengo.neto_pagar += valor
        devengo.save(update_fields=["prima_servicios", "neto_pagar", "updated_at"])
        liquidacion.devengo = devengo
        liquidacion.save(update_fields=["devengo", "updated_at"])
        return devengo

    @staticmethod
    @transaction.atomic
    def quitar(liquidacion: LiquidacionPrestacion, *, forzar: bool = False) -> None:
        """Saca la prima de la nomina y la deja libre otra vez.

        `forzar` (al eliminar la liquidacion): tambien si la nomina ya esta aprobada o pagada; se avisa
        al llamador con el valor devuelto por `Devengo` y su asiento se genera de nuevo.
        """
        liquidacion = LiquidacionPrestacion.objects.select_for_update().get(pk=liquidacion.pk)
        if not liquidacion.devengo_id:
            return
        devengo = (
            Devengo.objects.select_for_update(of=("self",))
            .select_related("periodo")
            .get(pk=liquidacion.devengo_id)
        )
        motivo = None if devengo.anulado else _editable(devengo)
        if motivo and not forzar:
            raise ValidationError({"devengo": motivo})
        valor = liquidacion.valor_prima or liquidacion.valor_total
        if not devengo.anulado:
            devengo.prima_servicios = max(Decimal("0"), devengo.prima_servicios - valor)
            devengo.neto_pagar -= valor
            devengo.save(update_fields=["prima_servicios", "neto_pagar", "updated_at"])
            if motivo:  # ya contabilizada: su asiento se rehace con el valor nuevo
                from apps.empleados.services.business_service import DevengoBusinessService

                DevengoBusinessService._rehacer_asientos(devengo)
        liquidacion.devengo = None
        liquidacion.save(update_fields=["devengo", "updated_at"])

    @staticmethod
    def resumen(liquidacion: LiquidacionPrestacion) -> str:
        """Texto para el usuario: en que nomina va la prima."""
        d = liquidacion.devengo
        if d is None:
            return ""
        return f"Va en la nómina {d.periodo_mes} ({d.get_estado_pago_display()}) por {formatear_cop(liquidacion.valor_prima, 0)}"


# ---------------------------------------------------------------------------------------------
# Calculo y generacion (la pantalla «Calcular prima de servicios» de la nomina del empleado)
# ---------------------------------------------------------------------------------------------
def _semestres(hoy: date, ultimo_corte: date | None, fecha_fin_contrato: date | None) -> list[dict]:
    """El semestre en curso y el anterior, con la fecha limite legal de pago (CST art. 306)."""
    primero = hoy.month <= 6
    lista = []
    for anio, es_primero in (
        (hoy.year, primero),
        (hoy.year if not primero else hoy.year - 1, not primero),
    ):
        if es_primero:
            fin, limite = date(anio, 6, 30), date(anio, 6, 30)
            nombre = f"Primer semestre {anio} (1 ene – 30 jun)"
        else:
            fin, limite = date(anio, 12, 31), date(anio, 12, 20)
            nombre = f"Segundo semestre {anio} (1 jul – 31 dic)"
        corte = min(fin, fecha_fin_contrato) if fecha_fin_contrato else fin
        lista.append(
            {
                "nombre": nombre,
                "fecha_corte": corte.isoformat(),
                "fecha_limite_pago": limite.isoformat(),
                "ya_liquidado": bool(ultimo_corte and ultimo_corte >= corte),
            }
        )
    return lista


def _json(valor):
    """Decimales y fechas a texto (la respuesta viaja por JSON y se guarda en un JSONField)."""
    if isinstance(valor, dict):
        return {k: _json(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_json(v) for v in valor]
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, date):
        return valor.isoformat()
    return valor


class PrimaCalculoService:
    """Prepara, calcula y genera la prima de servicios de un contrato."""

    @staticmethod
    def contexto(contrato: Contrato, plantilla_uuid=None) -> dict:
        """Lo que la pantalla necesita para abrirse: reglas de la plantilla, semestres y nominas por liquidar."""
        plantilla, reglas = resolver(plantilla_uuid, contrato.tipo, contrato)
        ultimo = NominaCalculationService.cortes_liquidados(contrato).get("prima")
        return {
            "empleado": contrato.empleado.nombre_completo,
            "contrato": {
                "uuid": str(contrato.uuid),
                "cargo": contrato.cargo,
                "tipo": contrato.get_tipo_display(),
                "salario_mensual": str(contrato.salario_mensual),
                "auxilio_transporte": str(contrato.auxilio_transporte),
                "fecha_inicio": contrato.fecha_inicio.isoformat(),
            },
            "causa_prima": reglas.flag("naturaleza", "prima"),
            "plantilla": {
                "uuid": str(plantilla.uuid) if plantilla else None,
                "nombre": plantilla.nombre if plantilla else "Reglas por defecto",
                "version": plantilla.version if plantilla else None,
            },
            "parametros": _json(reglas.datos["prima"]),
            "ultima_prima_liquidada_hasta": ultimo.isoformat() if ultimo else None,
            "semestres": _semestres(timezone.localdate(), ultimo, contrato.fecha_fin),
            "nominas": [
                {
                    "uuid": str(d.uuid),
                    "nombre": f"{d.periodo.nombre if d.periodo_id else d.periodo_mes} · "
                    f"pago {d.fecha_pago:%d/%m/%Y} · neto {formatear_cop(d.neto_pagar, 0)}",
                    "neto_pagar": str(d.neto_pagar),
                }
                for d in PrimaNominaService.nominas_disponibles(contrato)
            ],
        }

    @staticmethod
    def _preparar(contrato, datos, plantilla_uuid) -> dict:
        corte = parse_date(str(datos.get("fecha_corte") or ""))
        if corte is None:
            raise ValidationError(
                {"fecha_corte": "Escoja la fecha de corte de la prima (AAAA-MM-DD)."}
            )
        return LiquidacionService.preparar(
            contrato,
            "PRIMA_SERVICIOS",
            corte,
            opciones=LiquidacionFormalService.opciones_desde(datos),
            plantilla_uuid=plantilla_uuid or None,
            elaborado_por=str(datos.get("elaborado_por") or ""),
            observaciones=str(datos.get("observaciones") or ""),
        )

    @classmethod
    def calcular(cls, contrato: Contrato, datos, plantilla_uuid=None) -> dict:
        """Calcula SIN guardar: el valor, los pasos formula por formula y lo que viene de la plantilla."""
        campos = cls._preparar(contrato, datos, plantilla_uuid)
        desglose = campos["desglose_conceptos"]
        return {
            "valor_prima": str(campos["valor_prima"]),
            "dias": campos["dias_prima"],
            "fecha_inicio": campos["fecha_corte_prima"].isoformat()
            if campos["fecha_corte_prima"]
            else None,
            "fecha_corte": campos["fecha_corte"].isoformat(),
            "detalle": _json(desglose.get("prima_detalle", {})),
            "pasos": _json(desglose.get("pasos", [])),
            "plantilla": (campos.get("plantilla_snapshot") or {}).get("nombre"),
        }

    @classmethod
    @transaction.atomic
    def generar(
        cls, contrato: Contrato, datos, *, devengo_uuid=None, plantilla_uuid=None
    ) -> LiquidacionPrestacion:
        """Guarda la prima y, si se indica la nomina, la suma al sueldo de esa nomina («por liquidar»)."""
        campos = cls._preparar(contrato, datos, plantilla_uuid)
        devengo = None
        if devengo_uuid:
            devengo = Devengo.objects.filter(uuid=devengo_uuid, contrato=contrato).first()
            if devengo is None:
                raise ValidationError({"devengo_uuid": "Esa nómina no es del empleado."})
            if motivo := _editable(devengo):
                raise ValidationError({"devengo_uuid": motivo})
        liquidacion = LiquidacionService.crear_desde_campos(contrato, campos)
        if devengo:
            PrimaNominaService.agregar(liquidacion, devengo)
            liquidacion.refresh_from_db()
        return liquidacion
