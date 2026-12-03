"""Analiza la ESTRUCTURA del IVA de las facturas con su XML (SOLO LECTURA), con apps.facturas.services.estructura_iva_service.
Uso: djrun.py --revertir scripts/analizar_estructura_iva.py VENTA|COMPRA AAAA [numero ...] [--json salida.json]
Con numeros de factura imprime el detalle linea por linea; sin ellos, el resumen por tipo y las alertas."""

import json
import sys
from collections import defaultdict

from apps.facturas.models import Factura
from apps.facturas.services.estructura_iva_service import analizar_factura

args = [a for a in sys.argv[1:] if not a.startswith("--json")]
salida = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
if salida:
    args = [a for a in args if a != salida]
naturaleza, anio, numeros = args[0], int(args[1]), args[2:]
qs = Factura.objects.filter(naturaleza=naturaleza, fecha_emision__year=anio).order_by(
    "fecha_emision", "numero"
)
if numeros:
    qs = qs.filter(numero__in=numeros)
resumen = defaultdict(lambda: [0, 0.0])
todo = []
for f in qs:
    r = analizar_factura(f)
    todo.append(r)
    resumen[r["tipo"]][0] += 1
    resumen[r["tipo"]][1] += float(r.get("iva_cabecera") or 0) * (-1 if f.tipo == "NC" else 1)
    if numeros:
        print(
            f"\n=== {f.numero} {f.tipo} {f.estado} | tipo {r['tipo']} | modalidad guardada {r['modalidad_guardada']}"
        )
        print("   ", r["motivo"])
        print(
            "    subtotal",
            r.get("subtotal"),
            "iva cabecera",
            r.get("iva_cabecera"),
            "iva lineas",
            r.get("iva_lineas"),
            "base gravada",
            r.get("base_gravada"),
            "tarifa efectiva",
            r.get("tarifa_efectiva_pct"),
            "%",
        )
        print("    por tarifa:", r.get("por_tarifa"))
        for ln in r.get("lineas", []):
            print(
                "     -",
                ln["id"],
                ln["descripcion"][:90],
                "| cant",
                ln["cantidad"],
                "| valor",
                ln["valor"],
                "| tarifa",
                ln["tarifa_iva"],
                "| base",
                ln["base_gravable"],
                "| iva",
                ln["iva"],
                "|",
                ln["componente_aiu"] or "",
            )
        print("    aiu:", json.dumps(r.get("aiu"), ensure_ascii=False))
        print("    notas:", r.get("notas"))
        for a in r["alertas"]:
            print("    ALERTA:", a)
if not numeros:
    print(f"=== {naturaleza} {anio}: estructura del IVA por tipo")
    for t, (n, iva) in sorted(resumen.items()):
        print(f"   {t:26} n={n:>3} IVA {iva:>16,.2f}")
    print("=== alertas")
    for r in todo:
        for a in r["alertas"]:
            print("  ", r["numero"], r["tipo"], "|", a[:230])
if salida:
    json.dump(todo, open(salida, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
