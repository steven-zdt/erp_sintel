"""
FAC-003/FAC-004 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md): compara el parser UBL primario
(services/document_parser/xml_parser/parser.py::parse_to_dto) contra el "fallback legacy"
(apps/facturas/utils/ubl_parser.py::parse_ubl_to_dict) sobre una muestra de facturas REALES ya
guardadas (XML en FacturaAnexos), sin crear ni modificar ningun registro -- solo lectura.

Hallazgo 2026-11-05 (DEF-001 en el checklist): el fallback legacy no corre para NINGUN documento
AttachedDocument (el 100% de las facturas reales observadas) -- revienta con
"xpath() got an unexpected keyword argument 'ns'" en
_extraer_invoice_desde_attached_document() (llama a la funcion compartida de 2 argumentos con un
3er kwarg que no acepta). Camino hoy inactivo en Docker (FEATURE_DOCUMENT_PIPELINE=True).

Uso (dentro del contenedor web, via `manage.py shell < archivo`):
    python manage.py shell < scripts/fac003_comparar_parsers.py
"""

from decimal import Decimal

from lxml import etree

from apps.facturas.models import Factura
from apps.facturas.utils.ubl_parser import parse_ubl_to_dict
from services.document_parser.xml_parser.parser import parse_to_dto

TOLERANCIA = Decimal("0.02")


def d(v):
    return Decimal(str(v)) if v is not None else Decimal("0")


muestras = (
    Factura.objects.filter(anexos__isnull=False, tipo="FE")
    .select_related("anexos")
    .order_by("-id")[:40]
)

total = 0
equivalentes = 0
divergentes = []
errores_legacy = []

for f in muestras:
    xml = f.anexos.ubl_xml
    if not xml:
        continue
    total += 1
    xml_bytes = xml.encode("utf-8")
    try:
        dto_primario = parse_to_dto(xml_bytes, f"{f.numero}.xml")
    except Exception as exc:  # noqa: BLE001
        divergentes.append((f.numero, f"primario fallo: {exc.__class__.__name__}: {exc}"))
        continue

    try:
        root = etree.fromstring(xml_bytes)
        dto_legacy = parse_ubl_to_dict(root, xml_bytes=xml_bytes, naturaleza=f.naturaleza)
    except Exception as exc:  # noqa: BLE001
        errores_legacy.append((f.numero, f"{exc.__class__.__name__}: {exc}"))
        continue

    tot_p = dto_primario.get("totales") or {}
    sub_p, imp_p, tot_t_p = (
        d(tot_p.get("subtotal")),
        d(tot_p.get("impuestos")),
        d(tot_p.get("total")),
    )
    sub_l, imp_l, tot_t_l = (
        d(dto_legacy.get("subtotal")),
        d(dto_legacy.get("impuestos")),
        d(dto_legacy.get("total")),
    )
    n_items_p = len(dto_primario.get("items") or [])
    n_items_l = len(dto_legacy.get("items") or dto_legacy.get("lineas") or [])

    diffs = []
    if abs(sub_p - sub_l) > TOLERANCIA:
        diffs.append(f"subtotal {sub_p} vs {sub_l}")
    if abs(imp_p - imp_l) > TOLERANCIA:
        diffs.append(f"impuestos {imp_p} vs {imp_l}")
    if abs(tot_t_p - tot_t_l) > TOLERANCIA:
        diffs.append(f"total {tot_t_p} vs {tot_t_l}")
    if n_items_p != n_items_l:
        diffs.append(f"n_items {n_items_p} vs {n_items_l}")

    if diffs:
        divergentes.append((f.numero, "; ".join(diffs)))
    else:
        equivalentes += 1

print(f"Muestra: {total} facturas con XML guardado")
print(f"Equivalentes (primario == legacy, tolerancia {TOLERANCIA}): {equivalentes}")
print(f"Divergentes: {len(divergentes)}")
for numero, detalle in divergentes[:20]:
    print(f"  {numero}: {detalle}")
print(f"Errores del parser legacy (no comparables): {len(errores_legacy)}")
for numero, detalle in errores_legacy[:20]:
    print(f"  {numero}: {detalle}")
