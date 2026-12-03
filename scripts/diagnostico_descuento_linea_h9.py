"""Solo lectura. Causa raiz H9: las facturas con total x2 traen descuento a nivel de LINEA (AllowanceCharge).
Compara, por factura afectada, lo que da el parser actual (cabecera e items) contra lo persistido.
Uso: python scripts/djrun.py --revertir --settings=config.settings.prod scripts/diagnostico_descuento_linea_h9.py"""

import csv
import re
from decimal import Decimal as D

from apps.facturas.models import Factura, FacturaAnexos
from services.document_parser.xml_parser.parser import parse_to_dto

uuids = [
    r["uuid"]
    for r in csv.DictReader(
        open("reportes/facturas_total_distinto_del_xml.csv", encoding="utf-8-sig")
    )
]
ok = 0
for f in Factura.objects.filter(uuid__in=uuids).order_by("numero"):
    xml = FacturaAnexos.objects.get(factura=f).ubl_xml
    dto = parse_to_dto(xml.encode(), "x.xml")
    t = dto.get("totales") or {}
    desc_lineas = [
        D(m)
        for m in re.findall(r"<cac:InvoiceLine>.*?</cac:InvoiceLine>", xml, re.S)
        for m in re.findall(r"<cac:AllowanceCharge>.*?<cbc:Amount[^>]*>([\d.]+)<", m, re.S)
    ]
    items = dto.get("items") or []
    suma_items = sum(D(str(i.get("subtotal") or 0)) for i in items)
    es_x2 = abs(f.total - 2 * D(str(t.get("total") or 0))) <= D("0.02")
    ok += bool(desc_lineas) and es_x2
    print(
        f.numero,
        "dto_total",
        t.get("total"),
        "persistido",
        f.total,
        "desc_linea",
        sum(desc_lineas, D(0)),
        "suma_items_dto",
        suma_items,
        "x2" if es_x2 else "",
    )
print("con descuento de linea y x2:", ok, "de", len(uuids))
