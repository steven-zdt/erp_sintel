"""
Corrige el IVA de los items de las facturas cuyo IVA de items no cuadra con el de la cabecera (bug del parser que
calculaba subtotal x tarifa en vez de leer el TaxAmount del XML; AIU, varias tarifas, lineas excluidas).

Uso (con scripts/djrun.py):
    python scripts/djrun.py scripts/corregir_iva_items.py            # simulacion: solo informa
    python scripts/djrun.py scripts/corregir_iva_items.py --aplicar  # escribe

Por factura:
- con XML guardado (`xml_content`): se vuelve a leer con el parser corregido y cada item toma el IVA de su linea;
  solo se aplica si las lineas coinciden en numero y subtotal y la suma cuadra con la cabecera.
- sin XML: el IVA de la cabecera se reparte entre los items con tarifa > 0 en proporcion a su IVA calculado
  (subtotal x tarifa), asi un item del 5 % sigue llevando proporcionalmente IVA del 5 % (un solo item gravado =
  exacto; varios = aproximado). El ultimo item absorbe el redondeo para que la suma cuadre al centavo.
Solo toca `valor_iva` y `total` de ItemFactura (por update, sin save()). La cabecera, los asientos y las
retenciones no cambian: ya usaban el IVA de la cabecera.
"""

import sys
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Count, Sum

from apps.facturas.models import Factura, ItemFactura
from services.document_parser.xml_parser.parser import parse_to_dto

CENT = Decimal("0.01")
APLICAR = "--aplicar" in sys.argv


def _q(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def desde_xml(factura, items):
    try:
        dto = parse_to_dto(factura.xml_content.encode("utf-8"), f"{factura.numero}.xml")
    except Exception as exc:  # noqa: BLE001 - se informa y se cae al reparto
        return None, f"XML ilegible ({exc.__class__.__name__})"
    lineas = dto.get("items") or []
    if len(lineas) != len(items):
        return None, f"XML con {len(lineas)} lineas y {len(items)} items"
    nuevos = []
    for it, ln in zip(items, lineas, strict=True):
        if _q(ln["subtotal"]) != _q(it.subtotal):
            return (
                None,
                f"linea {ln.get('linea_id')}: subtotal XML {ln['subtotal']} != item {it.subtotal}",
            )
        nuevos.append(_q(ln.get("valor_iva") or 0))
    if abs(sum(nuevos) - factura.impuestos) > Decimal("1"):
        return (
            None,
            f"IVA del XML por lineas {sum(nuevos)} no cuadra con la cabecera {factura.impuestos}",
        )
    return nuevos, "XML"


def _peso(it):
    # IVA calculado del item (subtotal x su tarifa): mantiene la proporcion entre tarifas (5 % / 19 %).
    return it.subtotal * it.porcentaje_iva / Decimal("100")


def repartir(factura, items):
    gravados = [it for it in items if it.porcentaje_iva > 0] or list(items)
    base = sum((_peso(it) for it in gravados), Decimal("0"))
    nuevos = {it.id: Decimal("0.00") for it in items}
    acumulado = Decimal("0")
    for i, it in enumerate(gravados):
        if i == len(gravados) - 1:
            valor = factura.impuestos - acumulado
        else:
            valor = _q(factura.impuestos * _peso(it) / base) if base else Decimal("0.00")
        nuevos[it.id] = _q(valor)
        acumulado += _q(valor)
    return [nuevos[it.id] for it in items], (
        "unico item gravado"
        if len(gravados) == 1
        else f"reparto proporcional en {len(gravados)} items"
    )


afectadas = (
    Factura.objects.annotate(n_items=Count("items"), iva_items=Sum("items__valor_iva"))
    .filter(n_items__gt=0)
    .order_by("naturaleza", "fecha_emision")
)
cambios = 0
resumen = {}
with transaction.atomic():
    for f in afectadas:
        if abs(f.impuestos - (f.iva_items or Decimal("0"))) <= Decimal("1"):
            continue
        items = list(ItemFactura.objects.filter(factura=f).order_by("orden", "id"))
        nuevos, metodo = (None, "sin XML")
        if f.xml_content:
            nuevos, metodo = desde_xml(f, items)
        if nuevos is None:
            motivo = metodo
            nuevos, metodo = repartir(f, items)
            metodo = f"{metodo} ({motivo})"
        resumen[metodo.split(" (")[0]] = resumen.get(metodo.split(" (")[0], 0) + 1
        print(
            f"{f.id} {f.naturaleza} {f.numero} {f.fecha_emision.date()} cab {f.impuestos} "
            f"items {f.iva_items} -> {sum(nuevos)} | {metodo}"
        )
        for it, nuevo in zip(items, nuevos, strict=True):
            if nuevo != it.valor_iva:
                print(f"    item {it.id} [{it.porcentaje_iva}%] {it.valor_iva} -> {nuevo}")
                if APLICAR:
                    ItemFactura.objects.filter(pk=it.pk).update(
                        valor_iva=nuevo, total=it.subtotal + nuevo
                    )
                cambios += 1
    print("FACTURAS POR METODO:", resumen)
    print("ITEMS", "CORREGIDOS" if APLICAR else "A CORREGIR (simulacion)", cambios)
