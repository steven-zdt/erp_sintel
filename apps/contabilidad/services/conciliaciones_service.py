"""
Conciliaciones internas (plan post-auditoria, Fase 11): cada saldo que lleva un modulo contra el mayor, al corte.

Solo lectura y de uso interno: dicen cuanto es la diferencia y en que tercero o cuenta esta. No la corrigen ni crean
asientos de ajuste.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.apps import apps as django_apps
from django.db.models import Max, Q, Sum

from apps.contabilidad.models import MovimientoContable
from apps.contabilidad.services import activos_service, periodo_service

CERO = Decimal("0.00")
CUENTAS_CARTERA = ("1305",)
# Lo que el modulo de Cuentas por pagar lleva: proveedores, costos y gastos por pagar y prestamos de socios.
CUENTAS_POR_PAGAR = ("22", "2335", "235510")
NOTA_AUXILIAR = (
    "El saldo del módulo al corte es su saldo actual más los {pagos} posteriores al corte; las retenciones y notas "
    "registradas después del corte no se devuelven."
)


def conciliaciones(corte: date) -> dict:
    partidas = []
    if django_apps.is_installed("apps.bancos"):
        partidas.append(_bancos(corte))
    if django_apps.is_installed("apps.clientes"):
        partidas.append(_cartera(corte))
    if django_apps.is_installed("apps.proveedores"):
        partidas.append(_cuentas_por_pagar(corte))
    if django_apps.is_installed("apps.inventario"):
        partidas.extend(_activos(corte))
    return {"corte": corte, "partidas": partidas}


def _partida(clave, nombre, cuentas, libro, modulo, nota="", detalle=()) -> dict:
    diferencia = None if modulo is None else libro - modulo
    return {
        "clave": clave,
        "nombre": nombre,
        "cuentas": ", ".join(cuentas),
        "libro": libro,
        "modulo": modulo,
        "diferencia": diferencia,
        "cuadra": None if diferencia is None else not diferencia,
        "nota": nota,
        "detalle": list(detalle),
    }


def _bancos(corte: date) -> dict:
    from apps.bancos.models import ExtractoBancario

    libro = periodo_service.saldo_bancos(corte)
    extractos = None
    if (corte + timedelta(days=1)).month == corte.month:
        nota = "Solo se compara al último día de un mes."
    else:
        del_mes = ExtractoBancario.objects.filter(anio=corte.year, mes=corte.month)
        extractos = del_mes.aggregate(total=Sum("saldo_final"))["total"]
        if extractos is None:
            nota = f"No hay extracto cargado de {corte:%m/%Y}."
        else:
            mes = SimpleNamespace(fecha_fin=corte)
            nota = " ".join(b["detalle"] for b in periodo_service.bloqueos_conciliacion(mes))
    return _partida(
        "bancos",
        "Bancos contra extractos",
        periodo_service.CUENTAS_BANCARIAS,
        libro,
        extractos,
        nota,
    )


def _nit(valor) -> str:
    """El documento sin digito de verificacion, puntos ni espacios: asi lo escriben distinto el libro y el maestro."""
    return "".join(c for c in str(valor or "").split("-")[0] if c.isalnum()).upper()


def _mayor_por_tercero(prefijos, corte: date, signo: int) -> dict:
    en_cuentas = Q()
    for prefijo in prefijos:
        en_cuentas |= Q(cuenta_codigo__startswith=prefijo)
    filas = (
        MovimientoContable.objects.filter(
            en_cuentas, asiento__estado="APROBADO", asiento__fecha__lte=corte
        )
        .values("tercero_nit")
        .annotate(razon=Max("tercero_razon_social"), debe=Sum("debe"), haber=Sum("haber"))
    )
    saldos: dict = {}
    for fila in filas:
        saldo = saldos.setdefault(_nit(fila["tercero_nit"]), [CERO, ""])
        saldo[0] += signo * (fila["debe"] - fila["haber"])
        saldo[1] = saldo[1] or fila["razon"] or ""
    return saldos


def _modulo_por_tercero(documentos, pagos, llave_pago: str, tercero: str, corte: date) -> dict:
    """Saldo de cada tercero en el modulo al corte: el saldo actual de sus documentos emitidos hasta el corte, mas lo
    que se les pago despues."""
    posteriores = defaultdict(
        lambda: CERO,
        pagos.filter(fecha__gt=corte)
        .values_list(llave_pago)
        .annotate(total=Sum("monto"))
        .values_list(llave_pago, "total"),
    )
    saldos: dict = {}
    for doc in documentos.filter(
        Q(fecha_emision__lte=corte) | Q(fecha_emision__isnull=True)
    ).values("id", "saldo", f"{tercero}__numero_documento", f"{tercero}__razon_social"):
        saldo = saldos.setdefault(_nit(doc[f"{tercero}__numero_documento"]), [CERO, ""])
        saldo[0] += doc["saldo"] + posteriores[doc["id"]]
        saldo[1] = saldo[1] or doc[f"{tercero}__razon_social"] or ""
    return saldos


def _por_tercero(clave, nombre, cuentas, mayor: dict, modulo: dict, pagos: str) -> dict:
    detalle = []
    for nit in set(mayor) | set(modulo):
        en_libro, razon_libro = mayor.get(nit, (CERO, ""))
        en_modulo, razon_modulo = modulo.get(nit, (CERO, ""))
        if en_libro == en_modulo:
            continue
        detalle.append(
            {
                "referencia": nit,
                "nombre": (razon_modulo or razon_libro) if nit else "Sin tercero",
                "libro": en_libro,
                "modulo": en_modulo,
                "diferencia": en_libro - en_modulo,
            }
        )
    detalle.sort(key=lambda d: (-abs(d["diferencia"]), d["referencia"]))
    return _partida(
        clave,
        nombre,
        cuentas,
        sum((s[0] for s in mayor.values()), CERO),
        sum((s[0] for s in modulo.values()), CERO),
        NOTA_AUXILIAR.format(pagos=pagos),
        detalle,
    )


def _cartera(corte: date) -> dict:
    from apps.clientes.models import Cartera, PagoCliente

    return _por_tercero(
        "cartera",
        "Cartera de clientes",
        CUENTAS_CARTERA,
        _mayor_por_tercero(CUENTAS_CARTERA, corte, 1),
        _modulo_por_tercero(
            Cartera.objects.all(), PagoCliente.objects.all(), "cartera_id", "cliente", corte
        ),
        "cobros",
    )


def _cuentas_por_pagar(corte: date) -> dict:
    from apps.proveedores.models import CuentasPagar, PagoProveedor

    return _por_tercero(
        "cuentas_por_pagar",
        "Cuentas por pagar",
        CUENTAS_POR_PAGAR,
        _mayor_por_tercero(CUENTAS_POR_PAGAR, corte, -1),
        _modulo_por_tercero(
            CuentasPagar.objects.filter(anulada=False),
            PagoProveedor.objects.all(),
            "cuenta_pagar_id",
            "proveedor",
            corte,
        ),
        "pagos",
    )


def _activos(corte: date) -> list[dict]:
    auxiliar = activos_service.auxiliar(corte)
    cuentas = auxiliar["conciliacion"]
    detalle = [
        {
            "referencia": c["cuenta"],
            "nombre": c["nombre"],
            "libro": c["mayor"],
            "modulo": c["auxiliar"],
            "diferencia": c["diferencia"],
        }
        for c in cuentas
        if c["diferencia"]
    ]
    depreciacion = auxiliar["depreciacion"]
    sin_calculo = depreciacion["activos_sin_calculo"]
    return [
        _partida(
            "activos_fijos",
            "Activos fijos (costo)",
            (activos_service.GRUPO_ACTIVOS,),
            sum((c["mayor"] for c in cuentas), CERO),
            sum((c["auxiliar"] for c in cuentas), CERO),
            detalle=detalle,
        ),
        _partida(
            "depreciacion",
            "Depreciación acumulada",
            (activos_service.CUENTA_DEPRECIACION,),
            depreciacion["mayor"],
            None if sin_calculo else depreciacion["calculada"],
            f"{sin_calculo} activo(s) sin datos suficientes para calcular su depreciación."
            if sin_calculo
            else "",
        ),
    ]
