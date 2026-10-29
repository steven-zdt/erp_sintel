"""
Alertas de la resolucion DIAN de nomina electronica (rediseño UI de Empleados, 2026-10-29).

Avisa ANTES de que la emision de nominas se bloquee: el bloqueo real (resolucion vencida o
consecutivos agotados) ya lo aplica `NominaCalculationService` al numerar; aqui solo se
anticipa para que el usuario pida una resolucion nueva a tiempo.
"""

import datetime

from apps.empleados.models import ResolucionDIAN

# Umbrales del aviso preventivo.
DIAS_AVISO_VENCIMIENTO = 30
PORCENTAJE_AVISO_CONSECUTIVOS = 10
MINIMO_AVISO_CONSECUTIVOS = 10


def alerta_resolucion(resolucion: ResolucionDIAN, hoy: datetime.date | None = None) -> dict:
    """{nivel: ok|warning|danger, mensaje, numeros_disponibles, dias_para_vencer}."""
    hoy = hoy or datetime.date.today()
    disponibles = max(resolucion.rango_hasta - resolucion.consecutivo + 1, 0)
    total = resolucion.rango_hasta - resolucion.rango_desde + 1
    dias = (resolucion.fecha_fin - hoy).days
    umbral = max(MINIMO_AVISO_CONSECUTIVOS, total * PORCENTAJE_AVISO_CONSECUTIVOS // 100)

    if dias < 0:
        nivel, mensaje = "danger", "Vencida: pide una nueva resolución a la DIAN."
    elif disponibles == 0:
        nivel, mensaje = "danger", "Agotada: ya no quedan números para nuevas nóminas."
    elif hoy < resolucion.fecha_inicio:
        nivel, mensaje = "warning", f"Aún no aplica: empieza el {resolucion.fecha_inicio:%d/%m/%Y}."
    elif dias <= DIAS_AVISO_VENCIMIENTO:
        nivel = "warning"
        mensaje = "Vence hoy." if dias == 0 else f"Vence en {dias} días."
    elif disponibles <= umbral:
        nivel, mensaje = "warning", f"Por agotarse: quedan {disponibles} números."
    else:
        nivel, mensaje = "ok", f"Al día: quedan {disponibles} números."
    return {
        "nivel": nivel,
        "mensaje": mensaje,
        "numeros_disponibles": disponibles,
        "dias_para_vencer": dias,
    }


def alerta_resolucion_vigente(hoy: datetime.date | None = None) -> dict:
    """Alerta de la resolucion que numera hoy (la marcada vigente); si no hay, lo dice."""
    hoy = hoy or datetime.date.today()
    resolucion = ResolucionDIAN.objects.filter(vigente=True).order_by("-fecha_inicio").first()
    if resolucion is None:
        return {
            "nivel": "danger",
            "mensaje": "No hay una resolución DIAN vigente para numerar la nómina electrónica.",
            "resolucion": None,
        }
    alerta = alerta_resolucion(resolucion, hoy)
    alerta["resolucion"] = {
        "uuid": str(resolucion.uuid),
        "numero_resolucion": resolucion.numero_resolucion,
        "prefijo": resolucion.prefijo,
    }
    return alerta
