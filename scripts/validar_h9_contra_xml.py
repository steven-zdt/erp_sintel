"""Solo lectura. Valida las facturas del caso H9 contra su XML crudo (XPath directo, sin el parser del ERP):
numero, fecha, CUFE, emisor/receptor, tipo, totales, descuento por linea; y busca duplicados con 6 criterios.
Uso: docker compose exec -T web python scripts/djrun.py --revertir scripts/validar_h9_contra_xml.py"""

import csv
from collections import defaultdict
from decimal import Decimal as D

from django.db.models import Count
from lxml import etree

from apps.facturas.models import Factura, FacturaAnexos

NS = {
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
}


def x(node, path):
    r = node.xpath(path, namespaces=NS)
    return (r[0].text or "").strip() if r else ""


def d(v):
    return D(v) if v else D(0)


uuids = [
    r["uuid"]
    for r in csv.DictReader(
        open("reportes/facturas_total_distinto_del_xml.csv", encoding="utf-8-sig")
    )
]
facts = list(Factura.objects.filter(uuid__in=uuids).order_by("fecha_emision", "numero"))
print("facturas:", len(facts))
firmas = defaultdict(list)
for f in facts:
    an = FacturaAnexos.objects.get(factura=f)
    root = etree.fromstring(an.ubl_xml.encode())
    if etree.QName(root).localname == "AttachedDocument":
        sobre = root
        interno = root.xpath(
            "//cac:Attachment/cac:ExternalReference/cbc:Description", namespaces=NS
        )
        root = etree.fromstring(interno[0].text.strip().encode())
        print(
            "   (sobre",
            x(sobre, "/*/cbc:ID"),
            "fecha sobre",
            x(sobre, "/*/cbc:IssueDate"),
            x(sobre, "/*/cbc:IssueTime")[:8],
            ")",
        )
    tag = etree.QName(root).localname
    num = x(root, "/*/cbc:ID")
    fecha = x(root, "/*/cbc:IssueDate")
    hora = x(root, "/*/cbc:IssueTime")
    cufe = x(root, "/*/cbc:UUID")
    tipo = x(root, "/*/cbc:InvoiceTypeCode") or x(root, "/*/cbc:CreditNoteTypeCode")
    em_nit = x(root, "/*/cac:AccountingSupplierParty//cac:PartyTaxScheme/cbc:CompanyID")
    em_nom = x(root, "/*/cac:AccountingSupplierParty//cac:PartyTaxScheme/cbc:RegistrationName")
    re_nit = x(root, "/*/cac:AccountingCustomerParty//cac:PartyTaxScheme/cbc:CompanyID")
    re_nom = x(root, "/*/cac:AccountingCustomerParty//cac:PartyTaxScheme/cbc:RegistrationName")
    lm = "/*/cac:LegalMonetaryTotal/cbc:"
    ext, excl, incl, pay = (
        d(x(root, lm + k))
        for k in (
            "LineExtensionAmount",
            "TaxExclusiveAmount",
            "TaxInclusiveAmount",
            "PayableAmount",
        )
    )
    iva_x = d(x(root, "/*/cac:TaxTotal/cbc:TaxAmount"))
    lineas = root.xpath("/*/cac:InvoiceLine | /*/cac:CreditNoteLine", namespaces=NS)
    suma_ext = sum(d(x(ln, "cbc:LineExtensionAmount")) for ln in lineas)
    desc = sum(
        d(x(ln, "cac:AllowanceCharge[cbc:ChargeIndicator='false']/cbc:Amount")) for ln in lineas
    )
    items_db = list(f.items.all()) if hasattr(f, "items") else []
    suma_items_db = sum(i.subtotal for i in items_db)
    ok_cab = (num == f.numero) and (
        fecha == f.fecha_emision.date().isoformat()
        or fecha == f.fecha_emision.astimezone().date().isoformat()
    )
    ok_cufe = cufe == (f.cufe or "")
    ok_part = (em_nit == f.emisor_nit) and (re_nit == f.receptor_nit)
    print(
        f"{f.numero:>8} {tag[:4]} tipo={tipo} est={f.estado} nat={f.naturaleza} fecha_xml={fecha} {hora[:8]} fecha_db={f.fecha_emision:%Y-%m-%d %H:%M} "
        f"num={'OK' if ok_cab else 'DIF'} cufe={'OK' if ok_cufe else 'DIF'} partes={'OK' if ok_part else 'DIF'}"
    )
    print(
        f"         emisor={em_nit} {em_nom[:25]} receptor={re_nit} {re_nom[:25]} | XML: lineas={len(lineas)} sum_ext={suma_ext} ext={ext} excl={excl} iva={iva_x} total={incl} pagar={pay} desc_linea={desc} "
        f"| DB: sub={f.subtotal} iva={f.impuestos} total={f.total} items={len(items_db)} sum_items={suma_items_db}"
    )
    sig_items = tuple(sorted((i.codigo, str(i.cantidad), str(i.valor_unitario)) for i in items_db))
    firmas["cufe"].append((cufe, f.numero))
    firmas["numero+emisor"].append(((em_nit, num), f.numero))
    firmas["fecha+total_xml"].append(((fecha, incl), f.numero))
    firmas["total_xml"].append((incl, f.numero))
    firmas["items"].append((sig_items, f.numero))
    firmas["xml_sha"].append((hash(an.ubl_xml), f.numero))
print("\n--- duplicados entre las 19 (grupo de >1 por criterio) ---")
for crit, lst in firmas.items():
    g = defaultdict(list)
    for k, n in lst:
        g[k].append(n)
    rep = {k: v for k, v in g.items() if len(v) > 1}
    print(crit, "->", "ninguno" if not rep else [(v) for v in rep.values()])
print("\n--- duplicados en TODA la tabla Factura (cufe, emisor+numero) ---")

print(
    "cufe repetido:",
    Factura.objects.exclude(cufe__isnull=True)
    .exclude(cufe="")
    .values("cufe")
    .annotate(n=Count("id"))
    .filter(n__gt=1)
    .count(),
)
print(
    "emisor+numero repetido:",
    Factura.objects.values("emisor_nit", "numero").annotate(n=Count("id")).filter(n__gt=1).count(),
)
