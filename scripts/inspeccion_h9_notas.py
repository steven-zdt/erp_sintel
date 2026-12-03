"""Solo lectura: notas credito y filas NC ligadas al caso H9 + GVS sin XML."""

from apps.facturas.models import Factura, FacturaAnexos, NotaCredito
from services.document_parser.xml_parser.parser import parse_to_dto

print("== NotaCredito (todas) ==")
for n in NotaCredito.objects.select_related("factura").order_by("fecha_emision"):
    print(
        n.numero,
        "->",
        n.factura.numero,
        n.factura.estado,
        "| nota sub/imp/tot",
        n.subtotal,
        n.impuestos,
        n.total,
        "| factura total",
        n.factura.total,
        "| cude",
        (n.cude or "")[:8],
    )
print("== Facturas tipo NC (filas sombra) de GVS ==")
for f in Factura.objects.filter(emisor_nit="900298074", tipo="NC"):
    an = FacturaAnexos.objects.filter(factura=f).first()
    xml = (an.ubl_xml if an else "") or ""
    t = (parse_to_dto(xml.encode(), "x.xml").get("totales") or {}) if xml else {}
    print(f.numero, f.estado, f.total, "xml_total", t.get("total"), "xml?", bool(xml))
print("== GVS sin XML ==")
for f in Factura.objects.filter(emisor_nit="900298074").order_by("fecha_emision"):
    an = FacturaAnexos.objects.filter(factura=f).first()
    if not an or not an.ubl_xml:
        print(f.numero, f.tipo, f.estado, f.total, f.source_system)
d = parse_to_dto(FacturaAnexos.objects.get(factura__numero="1324636").ubl_xml.encode(), "x.xml")
for it in d.get("items") or []:
    print("ITEM_DTO", {k: it[k] for k in list(it)[:20]})
print({k: d["totales"][k] for k in d["totales"]})
f = Factura.objects.get(numero="1324636")
for i in f.items.order_by("orden"):
    print(
        "ITEM_DB",
        i.linea_id,
        i.codigo,
        i.cantidad,
        i.valor_unitario,
        i.porcentaje_iva,
        i.valor_iva,
        i.subtotal,
        i.total,
        i.orden,
    )
