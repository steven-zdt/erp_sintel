"""
Vencimiento de las facturas de venta en Cartera.

Una factura vence en la fecha que ella misma declara (`payment_due_date`): es el indicador general.
El plazo del cliente (`Cliente.dias_credito`, 30 dias calendario por defecto) es solo para el control y
el cobro de Cartera: reemplaza esa fecha unicamente cuando la factura no trae ninguna. Sin ninguna de
las dos no hay vencimiento que contrastar. Este modulo es la unica fuente de esa regla: el listado, los KPIs, el serializer y el
registro automatico la comparten.
"""

import datetime as dt

from django.db.models import (
    DateField,
    DurationField,
    ExpressionWrapper,
    F,
    OuterRef,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

ORIGEN_FACTURA = "FACTURA"
ORIGEN_CLIENTE = "CLIENTE"


def _a_fecha(valor):
    if isinstance(valor, dt.datetime):
        if timezone.is_aware(valor):
            valor = timezone.localtime(valor)
        return valor.date()
    return valor


def vencimiento_efectivo(fecha_emision, payment_due_date, dias_credito):
    """(fecha, origen) del vencimiento; (None, None) si no se puede determinar."""
    if payment_due_date:
        return _a_fecha(payment_due_date), ORIGEN_FACTURA
    emision = _a_fecha(fecha_emision)
    if emision and dias_credito is not None:
        return emision + dt.timedelta(days=dias_credito), ORIGEN_CLIENTE
    return None, None


def vence_para_cartera(factura, cliente, respaldo):
    """Vencimiento que se guarda al crear una fila de Cartera: la fecha de la factura o, si no trae,
    emision + plazo del cliente (`Cliente.dias_credito`); `respaldo` si no se puede determinar.
    Misma regla que la lista de Cartera (`vencimiento_efectivo`), para que no difieran."""
    vence, _origen = vencimiento_efectivo(
        factura.fecha_emision, factura.payment_due_date, getattr(cliente, "dias_credito", None)
    )
    return vence or respaldo


def dias_de_atraso(vence, hoy=None):
    """Dias que lleva vencida (0 si aun no vence o no hay fecha)."""
    if not vence:
        return 0
    hoy = hoy or timezone.localdate()
    return max((hoy - vence).days, 0)


def anotar_vencimiento(qs):
    """
    Agrega a un queryset de Factura `dias_credito_cliente` y `vence` (la fecha efectiva), para
    filtrar y agregar en la base sin recorrer filas. `cliente_uuid` es una referencia blanda.
    """
    from ..models import Cliente

    plazo = Cliente.objects.filter(uuid=OuterRef("cliente_uuid")).values("dias_credito")[:1]
    calculado = ExpressionWrapper(
        TruncDate("fecha_emision")
        + ExpressionWrapper(
            F("dias_credito_cliente") * Value(dt.timedelta(days=1)),
            output_field=DurationField(),
        ),
        output_field=DateField(),
    )
    return qs.annotate(dias_credito_cliente=Subquery(plazo)).annotate(
        vence=Coalesce("payment_due_date", calculado, output_field=DateField())
    )
