"""
Fase 2 del PLAN_ACCION_PARSEO (solo lectura): corre el parser principal (`parse_to_dto`) sobre TODOS los XML
guardados (FacturaAnexos.ubl_xml) y compara con (a) el helper del parser legacy `fast_get_cufe` y (b) lo que quedo
persistido en Factura. Reporta discrepancias por campo.  Uso: python scripts/djrun.py --settings=config.settings.prod scripts/comparar_parsers_ubl.py
"""

from collections import Counter
from decimal import Decimal

from django.utils.dateparse import parse_datetime

from apps.facturas.models import FacturaAnexos
from apps.facturas.utils.ubl_parser import _aware_issue_datetime, fast_get_cufe
from services.document_parser.xml_parser.parser import parse_to_dto

total = 0
errores = Counter()
disc = Counter()
ejemplos = {}


def nota(campo, ref, a, b):
    disc[campo] += 1
    ejemplos.setdefault(campo, []).append((ref, a, b))


def dec(x):
    try:
        return Decimal(str(x))
    except Exception:
        return None


for an in FacturaAnexos.objects.exclude(ubl_xml="").select_related("factura").iterator():
    total += 1
    f = an.factura
    ref = f.numero
    try:
        dto = parse_to_dto(an.ubl_xml.encode("utf-8"), "x.xml")
    except Exception as e:
        errores[type(e).__name__ + ":" + str(e)[:60]] += 1
        continue
    # (a) CUFE legacy vs principal
    leg = fast_get_cufe(an.ubl_xml.encode("utf-8"))
    cp = (dto.get("identificadores") or {}).get("cufe") or ""
    if (leg or "") != cp:
        nota("cufe_legacy_vs_principal", ref, leg, cp)
    # (b) principal vs persistido
    if dto.get("numero") != f.numero:
        nota("numero", ref, dto.get("numero"), f.numero)
    fe = parse_datetime(dto.get("fecha_emision") or "")
    if fe is None or fe != f.fecha_emision:
        nota("fecha_emision", ref, dto.get("fecha_emision"), f.fecha_emision.isoformat())
    tot = dto.get("totales") or {}
    for campo, val in (("subtotal", f.subtotal), ("impuestos", f.impuestos), ("total", f.total)):
        d = dec(tot.get(campo))
        if d is None or abs(d - (val or 0)) > Decimal("0.01"):
            nota(campo, ref, tot.get(campo), str(val))
    if (dto.get("emisor") or {}).get("nit", "").replace(".", "") != f.emisor_nit:
        nota("emisor_nit", ref, (dto.get("emisor") or {}).get("nit"), f.emisor_nit)
    if (dto.get("receptor") or {}).get("nit", "").replace(".", "") != f.receptor_nit:
        nota("receptor_nit", ref, (dto.get("receptor") or {}).get("nit"), f.receptor_nit)
    # (c) fecha del helper legacy sobre el mismo XML
    try:
        import re

        m = re.search(r"IssueDate>([^<]+)<", an.ubl_xml)
        h = re.search(r"IssueTime>([^<]+)<", an.ubl_xml)
        ld = _aware_issue_datetime(m.group(1) if m else None, h.group(1) if h else None)
        if ld is not None and fe is not None and ld != fe:
            nota("fecha_legacy_vs_principal", ref, ld.isoformat(), fe.isoformat())
    except Exception as e:
        errores["legacy_fecha:" + str(e)[:40]] += 1

print("XML analizados:", total)
print("errores del parser principal:", dict(errores))
print("discrepancias:", dict(disc))
for k, v in ejemplos.items():
    for e in v[:5]:
        print(" ", k, e)
