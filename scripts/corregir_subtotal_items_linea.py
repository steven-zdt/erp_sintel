"""
Corrige el subtotal/valor_unitario de los items cuyo subtotal no cuadra con la cabecera (bug del
parser que tomaba el precio de lista -- Price/PriceAmount -- en vez de LineExtensionAmount, que es
el valor real de la linea despues de un AllowanceCharge de LINEA; hallazgo real 395A231913,
2026-11-03, PLAN_ACCION_AUDITORIA_FACTURAS.md). No toca `valor_iva` (ya correcto desde
corregir_iva_items.py, 2026-10-31) ni ningun campo de la cabecera de Factura.

Uso (con scripts/djrun.py):
    python scripts/djrun.py scripts/corregir_subtotal_items_linea.py            # simulacion
    python scripts/djrun.py scripts/corregir_subtotal_items_linea.py --aplicar  # escribe

Por factura con discrepancia (|Factura.subtotal - suma(ItemFactura.subtotal)| > 1 peso):
- Requiere XML guardado (`FacturaAnexos.ubl_xml`). Sin XML: se informa y se omite (no hay forma de
  saber el subtotal real de cada linea sin volver a leer el documento original).
- Se re-parsea con el parser YA corregido (`parse_to_dto`) y se exige que el numero de lineas
  coincida; si no, se informa y se omite (no se adivina la correspondencia).
- Solo se aplica si la suma de los nuevos subtotales de linea cuadra con `Factura.subtotal` al
  peso (tolerancia 1).
- Actualiza unicamente `valor_unitario`/`subtotal`/`total` (recalculado como subtotal + valor_iva
  ya existente) de cada `ItemFactura`, por `.update()` (sin `save()`, que siempre recalcularia
  subtotal = cantidad x valor_unitario -- aqui se fija el valor correcto directo).
"""

import sys
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum

from apps.facturas.models import Factura, ItemFactura
from services.document_parser.xml_parser.parser import parse_to_dto

CENT = Decimal("0.01")
TOLERANCIA = Decimal("1.00")
APLICAR = "--aplicar" in sys.argv


def _q(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


facturas_con_discrepancia = []
for f in Factura.objects.filter(tipo="FE").annotate(suma_items=Sum("items__subtotal")):
    suma = f.suma_items or Decimal("0")
    if abs((f.subtotal or Decimal("0")) - suma) > TOLERANCIA:
        facturas_con_discrepancia.append(f)

print(f"Facturas con discrepancia item-vs-cabecera: {len(facturas_con_discrepancia)}")

omitidas_sin_xml = 0
omitidas_lineas_no_coinciden = 0
omitidas_no_cuadra = 0
corregidas = 0
items_cambiados = 0

with transaction.atomic():
    for f in facturas_con_discrepancia:
        tiene_xml = hasattr(f, "anexos") and bool(getattr(f.anexos, "ubl_xml", None))
        if not tiene_xml:
            print(f"  {f.numero}: SIN XML guardado, omitida")
            omitidas_sin_xml += 1
            continue

        items = list(ItemFactura.objects.filter(factura=f).order_by("orden", "id"))
        try:
            dto = parse_to_dto(f.anexos.ubl_xml.encode("utf-8"), f"{f.numero}.xml")
        except Exception as exc:  # noqa: BLE001
            print(f"  {f.numero}: XML ilegible ({exc.__class__.__name__}), omitida")
            omitidas_sin_xml += 1
            continue

        lineas = dto.get("items") or []
        if len(lineas) != len(items):
            print(
                f"  {f.numero}: XML con {len(lineas)} lineas, BD con {len(items)} items, omitida"
            )
            omitidas_lineas_no_coinciden += 1
            continue

        nuevos_subtotal = [_q(ln["subtotal"]) for ln in lineas]
        if abs(sum(nuevos_subtotal) - (f.subtotal or Decimal("0"))) > TOLERANCIA:
            print(
                f"  {f.numero}: suma de lineas del XML {sum(nuevos_subtotal)} no cuadra con "
                f"cabecera {f.subtotal}, omitida"
            )
            omitidas_no_cuadra += 1
            continue

        print(f"  {f.numero} ({f.naturaleza}): cabecera {f.subtotal}, aplicando por linea")
        cambio_en_esta = False
        for it, nuevo_subtotal, ln in zip(items, nuevos_subtotal, lineas, strict=True):
            if nuevo_subtotal == _q(it.subtotal):
                continue
            nuevo_vu = _q(ln["valor_unitario"])
            nuevo_total = nuevo_subtotal + (it.valor_iva or Decimal("0.00"))
            print(
                f"      item {it.id} [{it.descripcion[:40]!r}] subtotal {it.subtotal} -> "
                f"{nuevo_subtotal} (valor_unitario {it.valor_unitario} -> {nuevo_vu})"
            )
            cambio_en_esta = True
            items_cambiados += 1
            if APLICAR:
                ItemFactura.objects.filter(pk=it.pk).update(
                    valor_unitario=nuevo_vu, subtotal=nuevo_subtotal, total=nuevo_total
                )
        if cambio_en_esta:
            corregidas += 1

    print("\n=== RESUMEN ===")
    print(f"Facturas {'CORREGIDAS' if APLICAR else 'A CORREGIR (simulacion)'}: {corregidas}")
    print(f"Items {'corregidos' if APLICAR else 'a corregir'}: {items_cambiados}")
    print(f"Omitidas sin XML: {omitidas_sin_xml}")
    print(f"Omitidas (lineas no coinciden): {omitidas_lineas_no_coinciden}")
    print(f"Omitidas (suma no cuadra con cabecera): {omitidas_no_cuadra}")
