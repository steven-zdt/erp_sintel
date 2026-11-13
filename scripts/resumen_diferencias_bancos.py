"""Resumen de las bandejas de la Fase 6 (solo lectura). Uso: python scripts/djrun.py scripts/resumen_diferencias_bancos.py [desde hasta]"""

import sys
from datetime import date

from apps.bancos.services.correlacion_discrepancias_service import CorrelacionDiscrepanciasService

args = sys.argv[1:]
desde = date.fromisoformat(args[0]) if args else date(2026, 1, 1)
hasta = date.fromisoformat(args[1]) if len(args) > 1 else None
d = CorrelacionDiscrepanciasService.bandejas(desde, hasta)
print("RESUMEN", d["resumen"])
print("\n== Movimientos sin soporte")
for m in d["movimientos_sin_soporte"]:
    cli = (m["cliente"] or {}).get("nombre", "-")
    print(
        f"  {m['fecha']} {m['valor']:>14} {m['estado_conciliacion']:10} {m['lectura']:26} {cli[:30]:30} {m['descripcion'][:40]}"
    )
print("\n== Soportes sin movimiento")
for s in d["soportes_sin_movimiento"]:
    print(
        f"  {s.get('fecha_pago')} {s.get('valor')!s:>14} {s.get('remitente', '')[:30]:30} {s.get('asunto', '')[:50]}"
    )
print("\n== Discrepancias")
for x in d["discrepancias"]:
    m = x["movimiento"] or {}
    print(
        f"  {x['tipo']:24} {m.get('fecha', '')} {m.get('valor', '')!s:>14} {m.get('descripcion', '')[:34]:34} | {x['detalle'][:110]}"
    )
