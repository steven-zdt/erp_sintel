"""
Controles de un periodo contable (auditoria CTB-03 y CTB-10, 2026-11-27): conciliacion bancaria al cierre,
reapertura formal y bitacora.
"""

from decimal import Decimal
from typing import Any

from django.apps import apps as django_apps
from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from rest_framework.exceptions import ValidationError

from apps.contabilidad.guarda import reapertura_autorizada
from apps.contabilidad.models import (
    AsientoContable,
    BitacoraPeriodo,
    MovimientoContable,
    PeriodoContable,
)

MOTIVO_MINIMO = 10
CUENTAS_BANCARIAS = ("1110", "1120")  # bancos y cuentas de ahorro del PUC
TOLERANCIA_CONCILIACION = Decimal("1.00")
# Asientos registrados a partir de un movimiento del extracto (a mano o por script). Ningun extractor los genera de
# nuevo, y procesar o eliminar un extracto cambia sus movimientos: no se depuran (decision del usuario 2026-11-28).
ORIGEN_MOVIMIENTO_BANCARIO = ("bancos", "TransaccionBancaria")


def exigir_motivo(campo: str, motivo: Any) -> str:
    texto = str(motivo or "").strip()
    if len(texto) < MOTIVO_MINIMO:
        raise ValidationError({campo: f"Explique el motivo (minimo {MOTIVO_MINIMO} caracteres)."})
    return texto


def registrar(periodo, accion: str, usuario=None, motivo: str = "", detalle: dict | None = None):
    return BitacoraPeriodo.objects.create(
        periodo=periodo, accion=accion, usuario=usuario, motivo=motivo, detalle=detalle or {}
    )


def saldo_bancos(corte) -> Decimal:
    """Saldo del libro (asientos aprobados) en cuentas bancarias al `corte`, con su signo."""
    en_banco = Q()
    for prefijo in CUENTAS_BANCARIAS:
        en_banco |= Q(cuenta_codigo__startswith=prefijo)
    sumas = MovimientoContable.objects.filter(
        en_banco, asiento__estado="APROBADO", asiento__fecha__lte=corte
    ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
    return (sumas["debe"] or Decimal("0")) - (sumas["haber"] or Decimal("0"))


def extracto_en_sobregiro(corte) -> bool:
    """True si algun extracto del mes del corte cierra en negativo: solo entonces es un sobregiro y no un saldo sin
    conciliar."""
    if not django_apps.is_installed("apps.bancos"):
        return False
    from apps.bancos.models import ExtractoBancario

    return ExtractoBancario.objects.filter(
        anio=corte.year, mes=corte.month, saldo_final__lt=0
    ).exists()


def bloqueos_conciliacion(periodo) -> list[dict[str, Any]]:
    """El saldo de los extractos del mes contra el saldo del libro en cuentas bancarias, al fin del periodo.

    Bloquea el cierre salvo excepcion con motivo (queda en la bitacora). Se exige extracto de toda cuenta
    bancaria activa que ya tenga alguno.
    """
    if not django_apps.is_installed("apps.bancos"):
        return []
    from apps.bancos.models import CuentaBancaria, ExtractoBancario

    anio, mes = periodo.fecha_fin.year, periodo.fecha_fin.month
    del_mes = ExtractoBancario.objects.filter(anio=anio, mes=mes)
    con_extractos = ExtractoBancario.objects.filter(cuenta__activo=True).values("cuenta_id")
    faltan = sorted(
        CuentaBancaria.objects.filter(pk__in=con_extractos)
        .exclude(pk__in=del_mes.values("cuenta_id"))
        .values_list("nombre", flat=True)
    )
    libro = saldo_bancos(periodo.fecha_fin)
    extractos = del_mes.aggregate(total=Sum("saldo_final"))["total"] or Decimal("0")
    diferencia = libro - extractos
    descuadra = abs(diferencia) > TOLERANCIA_CONCILIACION
    if not faltan and not descuadra:
        return []
    partes = []
    if faltan:
        partes.append(f"Falta el extracto de {mes:02d}/{anio} de: {', '.join(faltan)}.")
    if descuadra:
        partes.append(
            f"El libro tiene {libro:,.2f} en bancos al {periodo.fecha_fin:%d/%m/%Y} y los extractos "
            f"{extractos:,.2f} (diferencia {diferencia:,.2f})."
        )
    return [
        {
            "tipo": "conciliacion_bancaria",
            "app": "bancos",
            "cantidad": len(faltan) or 1,
            "detalle": " ".join(partes),
            "accion_recomendada": "Conciliar en Bancos o cerrar con una excepcion justificada.",
            "autorizable": True,
            "saldo_libro": f"{libro:.2f}",
            "saldo_extractos": f"{extractos:.2f}",
        }
    ]


def asientos_sin_movimiento_bancario(corte) -> list[str]:
    """Numeros de los asientos hasta el `corte` cuyo movimiento del extracto ya no existe."""
    if not django_apps.is_installed("apps.bancos"):
        return []
    from apps.bancos.models import TransaccionBancaria

    app, modelo = ORIGEN_MOVIMIENTO_BANCARIO
    return list(
        AsientoContable.objects.filter(
            documento_origen_app=app,
            documento_origen_modelo=modelo,
            documento_origen_id__isnull=False,
            fecha__lte=corte,
        )
        .exclude(documento_origen_id__in=TransaccionBancaria.objects.values("pk"))
        .order_by("fecha", "numero")
        .values_list("numero", flat=True)
    )


def contar_asientos_de_movimientos(movimientos) -> int:
    """Cuantos asientos tienen como origen alguno de esos movimientos del extracto (ids o subconsulta)."""
    app, modelo = ORIGEN_MOVIMIENTO_BANCARIO
    return AsientoContable.objects.filter(
        documento_origen_app=app,
        documento_origen_modelo=modelo,
        documento_origen_id__in=movimientos,
    ).count()


def exigir_sin_cierre_anual(anio: int) -> None:
    from apps.contabilidad.services.cierre_anual_service import CierreAnualService

    asiento = CierreAnualService.asiento_de(anio)
    if asiento is not None:
        raise ValidationError(
            {
                "periodo": f"El año {anio} tiene cierre anual ({asiento.numero}): elimine primero ese "
                "asiento."
            }
        )


def vista_reapertura(periodo) -> dict[str, Any]:
    """Que pasa si se reabre: los documentos pendientes del mes se contabilizan solos si esta activado."""
    from apps.contabilidad.services.business_service import ContabilidadBusinessService

    return {
        "periodo": periodo.periodo,
        "estado": periodo.estado,
        "contabilizacion_automatica": bool(
            getattr(settings, "CONTABILIDAD_CONTABILIZACION_AUTOMATICA", False)
        ),
        "pendientes": ContabilidadBusinessService.documentos_sin_contabilizar(periodo),
    }


@transaction.atomic
def reabrir(periodo_id: int, motivo: Any, usuario=None) -> PeriodoContable:
    """Unica via para volver a abrir un periodo cerrado (decision del usuario 2026-11-27)."""
    periodo = PeriodoContable.objects.select_for_update().get(id=periodo_id)
    if periodo.estado != "CERRADO":
        raise ValidationError({"periodo": "Solo se reabre un periodo cerrado."})
    texto = exigir_motivo("motivo", motivo)
    exigir_sin_cierre_anual(periodo.fecha_inicio.year)
    detalle = {
        "fecha_cierre_anterior": periodo.fecha_cierre.isoformat() if periodo.fecha_cierre else None,
        "cerrado_por_anterior": periodo.cerrado_por_id,
    }
    with reapertura_autorizada():
        periodo.estado = "ABIERTO"
        periodo.fecha_cierre = None
        periodo.cerrado_por = None
        periodo.save(update_fields=["estado", "fecha_cierre", "cerrado_por"])
    registrar(periodo, "REAPERTURA", usuario=usuario, motivo=texto, detalle=detalle)
    return periodo
