"""
Cartera por edades a una fecha de corte (plan post-auditoria, Fase 8): cuanto debe cada cliente y desde cuando.

Parte de las obligaciones de Cartera. El vencimiento es el mismo que usa la pantalla (el de la factura o, si no
trae, emision mas el plazo del cliente). Solo lectura.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from apps.core.ejercicios import pago_no_gestionado
from apps.core.saldos import saldos_al_corte

from ..models import Cartera, PagoCliente
from .vencimiento import vence_para_cartera

CERO = Decimal("0.00")
# (clave, etiqueta, maximo de dias de atraso); el ultimo no tiene tope
TRAMOS = (
    ("por_vencer", "Por vencer", 0),
    ("d1_30", "1 a 30 días", 30),
    ("d31_60", "31 a 60 días", 60),
    ("d61_90", "61 a 90 días", 90),
    ("d91_180", "91 a 180 días", 180),
    ("d181_360", "181 a 360 días", 360),
    ("mas_360", "Más de 360 días", None),
)
NOTA = (
    "Solo incluye facturas registradas en Cartera. Los saldos del libro sin factura (por ejemplo la apertura) se ven "
    "en Contabilidad > Reportes > Conciliaciones."
)


def _tramo(dias: int) -> str:
    return next(clave for clave, _, maximo in TRAMOS if maximo is None or dias <= maximo)


def _porcentaje(valor: Decimal, total: Decimal) -> Decimal:
    return (valor * 100 / total).quantize(CERO) if total else CERO


def _facturas(uuids) -> dict:
    from apps.facturas.models import Factura

    campos = Factura.objects.filter(uuid__in=uuids).only(
        "uuid", "fecha_emision", "payment_due_date"
    )
    return {factura.uuid: factura for factura in campos}


def _vence(documento: dict, facturas: dict) -> date:
    """La fecha de la factura o, si no trae, emision mas el plazo del cliente; sin factura, la de la obligacion."""
    factura = facturas.get(documento["factura_uuid"])
    if factura is None:
        return documento["fecha_vencimiento"]
    plazo = SimpleNamespace(dias_credito=documento["cliente__dias_credito"])
    return vence_para_cartera(factura, plazo, documento["fecha_vencimiento"])


def edades(corte: date) -> dict:
    documentos = [
        d
        for d in saldos_al_corte(
            Cartera.objects.all(),
            PagoCliente.objects.all(),
            "cartera_id",
            corte,
            "numero_factura",
            "factura_uuid",
            "fecha_emision",
            "fecha_vencimiento",
            "cliente__numero_documento",
            "cliente__razon_social",
            "cliente__dias_credito",
        )
        # De un año historico no se sabe si se pago: no se envejece.
        if d["saldo_corte"] > 0 and not pago_no_gestionado(d["fecha_emision"])
    ]
    facturas = _facturas([d["factura_uuid"] for d in documentos if d["factura_uuid"]])

    clientes: dict = {}
    por_tramo: dict = defaultdict(lambda: CERO)
    for doc in sorted(documentos, key=lambda d: (d["fecha_emision"], d["numero_factura"])):
        vence = _vence(doc, facturas)
        dias = max((corte - vence).days, 0)
        tramo, saldo = _tramo(dias), doc["saldo_corte"]
        cliente = clientes.setdefault(
            doc["cliente__numero_documento"],
            {
                "nit": doc["cliente__numero_documento"],
                "nombre": doc["cliente__razon_social"],
                "total": CERO,
                "tramos": {clave: CERO for clave, _, _ in TRAMOS},
                "documentos": [],
            },
        )
        cliente["total"] += saldo
        cliente["tramos"][tramo] += saldo
        por_tramo[tramo] += saldo
        cliente["documentos"].append(
            {
                "factura": doc["numero_factura"],
                "emision": doc["fecha_emision"],
                "vence": vence,
                "dias": dias,
                "tramo": tramo,
                "saldo": saldo,
            }
        )

    total = sum(por_tramo.values(), CERO)
    for cliente in clientes.values():
        cliente["porcentaje"] = _porcentaje(cliente["total"], total)
    return {
        "corte": corte,
        "total": total,
        "vencido": total - por_tramo["por_vencer"],
        "tramos": [
            {
                "clave": clave,
                "nombre": nombre,
                "valor": por_tramo[clave],
                "porcentaje": _porcentaje(por_tramo[clave], total),
            }
            for clave, nombre, _ in TRAMOS
        ],
        "clientes": sorted(clientes.values(), key=lambda c: (-c["total"], c["nombre"])),
        "nota": NOTA,
    }
