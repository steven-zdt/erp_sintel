"""
Corrige las retenciones cargadas desde el XML de facturas con los codigos 05/06 invertidos (hasta 2026-10-31 el parser
guardaba 06 = ReteRenta como ReteIVA y 05 = ReteIVA como retefuente) y les pone la base y la tarifa, que el parser
no leia. Despues reconstruye el asiento de cada factura cuyo tipo de retencion cambio (la retencion iba a la cuenta
equivocada: 2367 en vez de 2365): borra su asiento y lo vuelve a generar con el Contabilizador (Modelo Pull). Los
asientos nuevos nacen en BORRADOR: los aprueba el usuario.

Uso (con scripts/djrun.py):
    python scripts/djrun.py scripts/corregir_retenciones_esquema.py              # solo informa
    python scripts/djrun.py --revertir scripts/corregir_retenciones_esquema.py --aplicar  # todo, y se deshace
    python scripts/djrun.py scripts/corregir_retenciones_esquema.py --aplicar     # escribe

Solo toca retenciones con origen `facturas.Factura` creadas desde el XML (base 0 y tarifa 0, sin notas): las que
crean Ventas, Gastos o la auditoria de cobros traen su base y tarifa y quedan fuera.
"""

import sys
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from apps.contabilidad.integracion.excepciones import AsientoYaExisteError
from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.models import AsientoContable, Retencion
from apps.facturas.models import Factura

APLICAR = "--aplicar" in sys.argv
CAMBIO_TIPO = {"RETEIVA": "RETEFUENTE", "RETEFUENTE": "RETEIVA"}


def _pct(monto, base):
    return (
        (monto / base * 100).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if base
        else Decimal("0")
    )


candidatas = Retencion.objects.filter(
    documento_origen_app="facturas",
    documento_origen_modelo="Factura",
    base=0,
    porcentaje=0,
    notas="",
    reversada=False,
).order_by("id")

facturas_a_recontabilizar: set[int] = set()
with transaction.atomic():
    for r in candidatas:
        f = Factura.objects.get(pk=r.documento_origen_id)
        nuevo_tipo = CAMBIO_TIPO.get(r.tipo, r.tipo)
        base = f.impuestos if nuevo_tipo == "RETEIVA" else f.subtotal
        pct = _pct(r.monto, base)
        choque = (
            nuevo_tipo != r.tipo
            and Retencion.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id=f.id,
                tipo=nuevo_tipo,
                reversada=False,
            ).exists()
        )
        print(
            f"ret {r.id} {f.numero} {f.emisor_razon_social[:28]} {r.naturaleza}: {r.tipo} -> {nuevo_tipo} "
            f"monto {r.monto} base {base} tarifa {pct} %"
            + ("  ** CHOQUE: ya existe ese tipo, se omite" if choque else "")
        )
        if choque or not APLICAR:
            continue
        Retencion.objects.filter(pk=r.pk).update(tipo=nuevo_tipo, base=base, porcentaje=pct)
        if nuevo_tipo != r.tipo:
            facturas_a_recontabilizar.add(f.id)

    if APLICAR and facturas_a_recontabilizar:
        for a in AsientoContable.objects.filter(
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id__in=facturas_a_recontabilizar,
            documento_origen_reversado=False,
        ):
            print(
                f"borra asiento {a.id} {a.numero} {a.estado} {a.fecha} (factura {a.documento_origen_id})"
            )
            a.delete()
        extractor = ExtractorFacturas()
        for dto in extractor.extraer_pendientes():
            if dto.documento_origen.id not in facturas_a_recontabilizar:
                continue
            try:
                nuevo = extractor.contabilizador.contabilizar(dto)
            except AsientoYaExisteError:
                print(f"  ya existe asiento para {dto.documento_origen.numero}")
                continue
            print(
                f"  asiento nuevo {nuevo.id} {nuevo.numero} {nuevo.estado} ({dto.documento_origen.numero})"
            )
            for m in nuevo.movimientos.all():
                print(f"      {m.cuenta_codigo} {m.descripcion} D {m.debe} H {m.haber}")
    print("FACTURAS RECONTABILIZADAS:", sorted(facturas_a_recontabilizar))
