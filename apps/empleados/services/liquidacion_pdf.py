"""PDF de la liquidacion de contrato de trabajo con el formato oficial de SINTEL."""

import logging
from io import BytesIO
from types import SimpleNamespace

from django.template.loader import get_template

from apps.empleados.models import LiquidacionPrestacion
from apps.empleados.services.liquidacion_formal import (
    CONCEPTOS_POR_TIPO,
    LiquidacionFormalService,
)
from apps.empresa.models import Empresa

try:
    from xhtml2pdf import pisa
except ImportError:  # pragma: no cover
    pisa = None

logger = logging.getLogger(__name__)

TEMPLATE = "empleados/liquidacion_pdf.html"


def _fmt(fecha) -> str:
    return fecha.strftime("%d/%m/%Y")


class LiquidacionPDFService:
    @staticmethod
    def hoja_de(liquidacion: LiquidacionPrestacion) -> SimpleNamespace:
        """Datos de la hoja oficial. Las liquidaciones anteriores a la hoja (sin `fecha_terminacion`)
        se recalculan con los datos del contrato y la fecha de corte, con las mismas formulas."""
        if liquidacion.fecha_terminacion:
            datos = {c: getattr(liquidacion, c) for c in LiquidacionFormalService.CAMPOS_MODELO}
        else:
            contrato = liquidacion.contrato
            datos = LiquidacionFormalService.calcular(
                fecha_inicio=contrato.fecha_inicio,
                fecha_terminacion=liquidacion.fecha_corte,
                sueldo_basico=contrato.salario_mensual,
                auxilio_transporte=contrato.auxilio_transporte,
                tipo_liquidacion=liquidacion.tipo_liquidacion,
                dias_salario_pendientes=(liquidacion.desglose_conceptos or {}).get(
                    "dias_salario_pendiente", 0
                ),
                indemnizacion=(liquidacion.desglose_conceptos or {}).get("indemnizacion", 0),
                otras_deducciones=(liquidacion.desglose_conceptos or {}).get(
                    "prestamos_deducidos", 0
                ),
            )
        return SimpleNamespace(
            **datos,
            cargo=liquidacion.cargo or liquidacion.contrato.cargo or "",
            causa_liquidacion=liquidacion.causa_liquidacion,
            elaborado_por=liquidacion.elaborado_por,
            tipo_liquidacion=liquidacion.tipo_liquidacion,
        )

    @staticmethod
    def conceptos(h: SimpleNamespace) -> list[dict]:
        """Filas del cuadro "Resumen liquidacion pagos": concepto, operacion matematica y total."""

        def m(valor) -> str:
            return f"${int(round(valor)):,}".replace(",", ".")

        parcial = h.tipo_liquidacion in CONCEPTOS_POR_TIPO
        filas = [
            {
                "concepto": "Vacaciones",
                "calculo": f"{m(h.sueldo_basico)} / 720 x {h.dias_vacaciones_pendientes.normalize():f}",
                "total": h.valor_vacaciones,
            },
            {
                "concepto": "Cesantías",
                "calculo": f"{m(h.total_base_liquidacion)} / 360 x {h.dias_cesantias}",
                "total": h.valor_cesantias,
            },
            {
                "concepto": "Intereses de cesantías",
                "calculo": f"{m(h.valor_cesantias)} / 360 x {h.dias_intereses} x 12 %",
                "total": h.valor_intereses_cesantias,
            },
            {
                "concepto": "Prima de servicios"
                + (
                    f" {_fmt(h.fecha_corte_prima)} al {_fmt(h.fecha_terminacion)}"
                    if h.fecha_corte_prima
                    else ""
                ),
                "calculo": f"{m(h.total_base_liquidacion)} / 360 x {h.dias_prima}",
                "total": h.valor_prima,
            },
        ]
        if parcial:
            # Una liquidacion parcial solo muestra el concepto que paga.
            incluidos = CONCEPTOS_POR_TIPO[h.tipo_liquidacion]
            return [
                fila
                for fila, clave in zip(
                    filas, ("vacaciones", "cesantias", "intereses", "prima"), strict=True
                )
                if clave in incluidos
            ]
        if h.salario_pendiente:
            filas.append(
                {
                    "concepto": "Salario pendiente",
                    "calculo": f"{m(h.sueldo_basico)} / 30 x {h.dias_salario_pendientes}",
                    "total": h.salario_pendiente,
                }
            )
        if h.horas_extras_pendientes:
            filas.append(
                {
                    "concepto": "Horas extras pendientes",
                    "calculo": "Según reporte",
                    "total": h.horas_extras_pendientes,
                }
            )
        if h.indemnizacion:
            filas.append(
                {
                    "concepto": "Indemnización",
                    "calculo": "Terminación sin justa causa (CST art. 64)",
                    "total": h.indemnizacion,
                }
            )
        return filas

    @classmethod
    def contexto(cls, liquidacion: LiquidacionPrestacion, *, para_pdf: bool) -> dict:
        empresa = Empresa.get_solo()
        nit = (empresa.nit or "").strip()
        dv = (empresa.dv or "").strip()
        h = cls.hoja_de(liquidacion)
        parcial = liquidacion.tipo_liquidacion in CONCEPTOS_POR_TIPO
        periodo = None
        if parcial:
            clave = {
                "PRIMA_SERVICIOS": ("fecha_corte_prima", "dias_prima", "Prima de servicios"),
                "CESANTIAS": ("fecha_corte_cesantias", "dias_cesantias", "Cesantías e intereses"),
                "VACACIONES": ("fecha_corte_vacaciones", "dias_vacaciones", "Vacaciones"),
            }[liquidacion.tipo_liquidacion]
            periodo = {
                "concepto": clave[2],
                "desde": getattr(h, clave[0]),
                "hasta": h.fecha_terminacion,
                "dias": getattr(h, clave[1]),
            }
        return {
            "parcial": parcial,
            "periodo": periodo,
            "titulo": (
                f"Liquidación de {periodo['concepto'].lower()}"
                if parcial
                else "Liquidación de contrato de trabajo"
            ),
            "liquidacion": liquidacion,
            "empleado": liquidacion.empleado,
            "contrato": liquidacion.contrato,
            "empresa": empresa,
            "nit_completo": f"{nit}-{dv}" if nit and dv and "-" not in nit else nit,
            "h": h,
            "conceptos": cls.conceptos(h),
            "tipo_contrato_texto": "por obra y labor"
            if liquidacion.contrato.tipo == "OBRA"
            else "",
            "para_pdf": para_pdf,
        }

    @classmethod
    def generar_pdf(cls, liquidacion: LiquidacionPrestacion) -> bytes:
        if pisa is None:  # pragma: no cover
            raise RuntimeError("xhtml2pdf no esta instalado.")
        html = get_template(TEMPLATE).render(cls.contexto(liquidacion, para_pdf=True))
        salida = BytesIO()
        estado = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), salida, encoding="UTF-8")
        if estado.err:
            logger.error("Error generando el PDF de la liquidacion %s", liquidacion.uuid)
            raise RuntimeError("No se pudo generar el PDF de la liquidacion.")
        return salida.getvalue()
