"""Pagos de nomina y liquidaciones (decision del usuario 2026-11-23).

- `empleados.PeriodoNomina` PAGADO/CERRADO: DEBE 250505 (una linea por empleado, con su documento) /
  HABER 111005 por el neto de sus nominas pagadas.
- `empleados.LiquidacionPrestacion` PAGADO: DEBE el gasto de cada prestacion / HABER 111005 por lo
  pagado y HABER 136595 por el prestamo que descuenta (hasta donde alcanzan las prestaciones). Si trae
  salario, indemnizacion u otro descuento queda para revision manual.

La fecha es la del pago real del periodo (o la planeada) y la del corte en la liquidacion, que no guarda
fecha de pago.
"""

from datetime import date
from decimal import Decimal

from apps.contabilidad.models import AsientoContable
from apps.empleados.models import LiquidacionPrestacion, PeriodoNomina

from ..dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from .base import AbstractExtractor, DocumentoEnriquecido, ParaRevision

APP = "empleados"


def _hechos(modelo: str):
    return AsientoContable.objects.filter(
        documento_origen_app=APP, documento_origen_modelo=modelo, documento_origen_reversado=False
    ).values("documento_origen_id")


def _tercero(empleado) -> TerceroSnapshot:
    return TerceroSnapshot(
        tipo=TipoTercero.EMPLEADO,
        id_origen=empleado.id,
        nit=empleado.numero_documento,
        razon_social=empleado.nombre_completo,
    )


def _pasivo_por_empleado(devengos) -> list[LineaTransaccion]:
    """Lo que se le cancela a cada empleado, para que el auxiliar de 250505 quede por tercero."""
    netos: dict[int, Decimal] = {}
    empleados = {}
    for d in devengos:
        netos[d.empleado_id] = netos.get(d.empleado_id, Decimal("0")) + d.neto_pagar
        empleados[d.empleado_id] = d.empleado
    return [
        LineaTransaccion(
            concepto="PASIVO_NOMINA_POR_PAGAR",
            monto=abs(neto),
            lado="DEBE" if neto > 0 else "HABER",
            tercero=_tercero(empleados[pk]),
        )
        for pk, neto in sorted(netos.items())
        if neto
    ]


class ExtractorPagosNomina(AbstractExtractor):
    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        periodos = (
            PeriodoNomina.objects.filter(estado__in=("PAGADO", "CERRADO"))
            .exclude(id__in=_hechos("PeriodoNomina"))
            .prefetch_related("devengos__empleado")
            .order_by("fecha_inicio")
        )
        dtos = []
        for p in periodos:
            vigentes = [d for d in p.devengos.all() if not d.anulado]
            neto = sum((d.neto_pagar for d in vigentes), Decimal("0"))
            if neto <= 0:
                continue
            dtos.append(
                TransaccionEconomica(
                    tipo=TipoTransaccion.PAGO_NOMINA,
                    fecha=p.fecha_pago_real or p.fecha_pago,
                    descripcion=f"Pago de nomina {p.nombre}",
                    tercero=None,
                    lineas=[
                        *_pasivo_por_empleado(vigentes),
                        LineaTransaccion(concepto="BANCOS_PAGO_NOMINA", monto=neto, lado="HABER"),
                    ],
                    documento_origen=DocumentoOrigen(
                        app_label=APP, modelo="PeriodoNomina", id=p.id, numero=f"PAGO-NOM-{p.id}"
                    ),
                )
            )
        return dtos

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        return []


class ExtractorLiquidaciones(AbstractExtractor):
    CONCEPTOS = (
        ("valor_cesantias", "LIQ_CESANTIAS"),
        ("valor_intereses_cesantias", "LIQ_INTERESES_CESANTIAS"),
        ("valor_prima", "LIQ_PRIMA"),
        ("valor_vacaciones", "LIQ_VACACIONES"),
    )

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        return [
            self._mapear(liq, lineas) for liq, lineas, motivo in self._clasificar() if not motivo
        ]

    def revision_manual(self) -> list[ParaRevision]:
        return [
            ParaRevision(f"LIQ-{liq.id} {liq.empleado.nombre_completo}", liq.fecha_corte, motivo)
            for liq, _lineas, motivo in self._clasificar()
            if motivo
        ]

    def _clasificar(self):
        """(liquidacion, lineas, motivo) de las pagadas sin asiento; con motivo no se contabiliza sola."""
        pendientes = (
            # Las que van en una nomina se contabilizan con ella (un solo asiento).
            LiquidacionPrestacion.objects.filter(estado="PAGADO", devengo__isnull=True)
            .exclude(id__in=_hechos("LiquidacionPrestacion"))
            .select_related("empleado")
            .order_by("fecha_corte", "id")
        )
        for liq in pendientes:
            lineas = [
                LineaTransaccion(concepto=concepto, monto=valor, lado="DEBE")
                for campo, concepto in self.CONCEPTOS
                if (valor := getattr(liq, campo) or Decimal("0")) > 0
            ]
            total = sum((li.monto for li in lineas), Decimal("0"))
            if total <= 0:
                yield liq, [], "no trae prima, cesantias ni vacaciones"
                continue
            prestamo = liq.otras_deducciones or Decimal("0")
            otros = (
                liq.salario_pendiente,
                liq.horas_extras_pendientes,
                liq.indemnizacion,
                liq.deduccion_salud,
                liq.deduccion_pension,
            )
            if abs(total - prestamo - liq.valor_total) > Decimal("1") or (prestamo and any(otros)):
                yield (
                    liq,
                    [],
                    "trae salario, horas extras, indemnizacion o descuentos sin cuenta definida",
                )
                continue
            recuperado = min(prestamo, total)
            lineas.extend(
                LineaTransaccion(concepto=concepto, monto=valor, lado="HABER")
                for concepto, valor in (
                    ("LIQ_PRESTAMOS", recuperado),
                    ("BANCOS_PAGO_NOMINA", total - recuperado),
                )
                if valor > 0
            )
            yield liq, lineas, ""

    @staticmethod
    def _mapear(liq, lineas) -> TransaccionEconomica:
        e = liq.empleado
        return TransaccionEconomica(
            tipo=TipoTransaccion.PAGO_LIQUIDACION,
            fecha=liq.fecha_corte,
            descripcion=f"{liq.get_tipo_liquidacion_display()} {e.nombre_completo}",
            tercero=_tercero(e),
            lineas=lineas,
            documento_origen=DocumentoOrigen(
                app_label=APP,
                modelo="LiquidacionPrestacion",
                id=liq.id,
                numero=f"LIQ-{liq.id}",
            ),
        )

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        return []
