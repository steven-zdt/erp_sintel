"""
Solo lectura: cruza, por bimestre, el listado oficial de la DIAN (reporte "Documentos recibidos"/emitidos) contra
las facturas del ERP, para saber si las casillas del F-2593 (39 ingresos, 66 IVA generado, 67 IVA descontable) estan
completas antes de presentarlas.

- Compras: documentos de la DIAN que el ERP no tiene (IVA descontable sin capturar) y compras ACEPTADA del ERP que
  la DIAN no lista (IVA que podria no ser descontable).
- Ventas: si el listado trae emitidos, el mismo cruce; ademas, huecos en la numeracion de cada prefijo de venta del
  ano (un consecutivo que falta puede ser una venta no cargada).

Uso (contenedor web):
    python scripts/djrun.py --revertir scripts/auditar_dian_vs_erp_anio.py 2026 [listado.xlsx] [salida.json]
"""

import json
import re
import sys
from collections import defaultdict
from decimal import Decimal

from apps.empresa.models import Empresa
from apps.empresa.services.liquidacion_dian import como_json
from apps.facturas.models import Factura, NotaCredito
from services.document_parser.facturas.list_parser import parse_invoice_list

anio = int(sys.argv[1])
ruta = sys.argv[2] if len(sys.argv) > 2 else f"/app/facturas_dian_list/facturas_{anio}.xlsx"
salida = sys.argv[3] if len(sys.argv) > 3 else f"/tmp/auditoria_dian_{anio}.json"
NIT = Empresa.get_solo().nit
CERO = Decimal("0")


def bim(fecha) -> int:
    return (fecha.month + 1) // 2


with open(ruta, "rb") as fh:
    filas = parse_invoice_list(fh.read())["rows"]
filas = [
    r
    for r in filas
    if r.get("issue_date")
    and r["issue_date"].year == anio
    and not (r.get("document_type") or "").startswith("Application")
]

cufes = {c.lower() for c in Factura.objects.exclude(cufe="").values_list("cufe", flat=True) if c}
cudes = {
    c.lower() for c in NotaCredito.objects.exclude(cude="").values_list("cude", flat=True) if c
}
cufes_fact_nc = {
    c.lower()
    for c in Factura.objects.filter(tipo="NC").exclude(cufe="").values_list("cufe", flat=True)
    if c
}


def en_erp(r) -> bool:
    c, d = (r.get("cufe") or "").lower(), (r.get("cude") or "").lower()
    return (bool(c) and c in cufes) or (bool(d) and (d in cudes or d in cufes_fact_nc))


res = {"anio": anio, "listado": ruta, "nit": NIT, "bimestres": {}}
por_bim = defaultdict(
    lambda: {
        "dian_compras": 0,
        "dian_compras_iva": CERO,
        "dian_ventas": 0,
        "dian_ventas_total": CERO,
        "faltan_en_erp": [],
        "erp_no_en_dian": [],
    }
)
lado_de = {}
for r in filas:
    es_compra = (r.get("receiver_nit") or "") == NIT
    es_venta = (r.get("emitter_nit") or "") == NIT
    if not (es_compra or es_venta):
        continue
    b = por_bim[bim(r["issue_date"])]
    signo = Decimal("-1") if r.get("cude") else Decimal("1")
    if es_compra:
        b["dian_compras"] += 1
        b["dian_compras_iva"] += signo * (r.get("iva") or CERO)
    else:
        b["dian_ventas"] += 1
        b["dian_ventas_total"] += signo * (r.get("total") or CERO)
    if not en_erp(r):
        b["faltan_en_erp"].append(
            {
                "lado": "COMPRA" if es_compra else "VENTA",
                "tipo": r.get("document_type"),
                "numero": f"{r.get('prefix') or ''}{r.get('document_number') or ''}",
                "fecha": r["issue_date"].isoformat(),
                "nit": r.get("emitter_nit") if es_compra else r.get("receiver_nit"),
                "nombre": r.get("emitter_name") if es_compra else r.get("receiver_name"),
                "iva": r.get("iva"),
                "total": r.get("total"),
                "estado_dian": r.get("status"),
            }
        )
    for k in ("cufe", "cude"):
        if r.get(k):
            lado_de[r[k].lower()] = "COMPRA" if es_compra else "VENTA"

hay_ventas_en_listado = any(v["dian_ventas"] for v in por_bim.values())
for f in Factura.objects.filter(
    fecha_emision__year=anio, estado="ACEPTADA", naturaleza__in=["COMPRA", "VENTA"]
).only(
    "numero", "naturaleza", "tipo", "cufe", "fecha_emision", "impuestos", "total", "source_system"
):
    if f.naturaleza == "VENTA" and not hay_ventas_en_listado:
        continue
    if (f.cufe or "").lower() in lado_de:
        continue
    por_bim[bim(f.fecha_emision)]["erp_no_en_dian"].append(
        {
            "lado": f.naturaleza,
            "numero": f.numero,
            "tipo": f.tipo,
            "fecha": f.fecha_emision.date().isoformat(),
            "iva": f.impuestos,
            "total": f.total,
            "origen": f.source_system,
        }
    )

# Huecos de numeracion en las ventas del ano, por prefijo
huecos = {}
numeros = defaultdict(list)
for n in Factura.objects.filter(
    fecha_emision__year=anio, naturaleza="VENTA", tipo="FE"
).values_list("numero", flat=True):
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", n or "")
    if m:
        numeros[m.group(1).upper()].append(int(m.group(2)))
for pref, ns in numeros.items():
    ns = sorted(set(ns))
    faltan = [x for x in range(ns[0], ns[-1] + 1) if x not in ns]
    huecos[pref] = {"desde": ns[0], "hasta": ns[-1], "cargadas": len(ns), "faltan": faltan}

res["hay_ventas_en_listado"] = hay_ventas_en_listado
res["bimestres"] = {str(k): v for k, v in sorted(por_bim.items())}
res["huecos_numeracion_ventas"] = huecos
with open(salida, "w", encoding="utf-8") as fh:
    json.dump(como_json(res), fh, ensure_ascii=False, indent=1, default=str)

print(
    f"listado {ruta}: {len(filas)} documentos del {anio}; trae emitidos (ventas): {hay_ventas_en_listado}"
)
for k, v in sorted(por_bim.items()):
    print(
        f"B{k}: DIAN compras {v['dian_compras']} IVA {v['dian_compras_iva']:,.0f} | ventas {v['dian_ventas']} | "
        f"faltan en ERP {len(v['faltan_en_erp'])} | ERP no en DIAN {len(v['erp_no_en_dian'])}"
    )
for pref, h in huecos.items():
    print(
        f"ventas {pref}{h['desde']}-{pref}{h['hasta']}: {h['cargadas']} cargadas, faltan {h['faltan']}"
    )
print(f"OK {salida}")
