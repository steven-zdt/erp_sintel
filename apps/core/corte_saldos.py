"""Corte de saldos iniciales: ultimo dia cubierto por el asiento de apertura.

Todo documento con fecha de negocio <= este corte ya esta resumido en los saldos iniciales y no
debe generar asientos, Cartera automatica ni deuda pendiente (Fase 0 de ejercicios anuales).
"""

from datetime import date, datetime

from django.conf import settings
from django.utils import timezone


def fecha_corte_saldos_iniciales() -> date:
    """Ultimo dia cubierto por el asiento de saldos iniciales (settings)."""
    return date.fromisoformat(str(settings.CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES))


def fecha_local(valor) -> date | None:
    """Fecha de negocio (zona horaria local) de un date/datetime; None si no hay valor."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        if timezone.is_aware(valor):
            valor = timezone.localtime(valor)
        return valor.date()
    return valor


def es_anterior_o_igual_al_corte(valor) -> bool:
    """True si la fecha de negocio cae en el periodo ya cubierto por los saldos iniciales."""
    fecha = fecha_local(valor)
    return fecha is not None and fecha <= fecha_corte_saldos_iniciales()
