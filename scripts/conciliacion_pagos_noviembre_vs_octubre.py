"""[PLAN-V2 E-1] Prueba si los pagos a proveedores fechados en NOVIEMBRE corresponden a movimientos bancarios de
enero a octubre que quedaron sin identificar.

El libro tiene 79 pagos a proveedores fechados en noviembre de 2026 por -17.669.124,99 y no hay extracto de
noviembre cargado. Si esos pagos en realidad salieron del banco en octubre o antes, estan mal fechados y explican
parte de la diferencia de la conciliacion. Esta prueba los cruza por VALOR contra los movimientos del extracto de
enero a octubre que no encontraron pareja, y reporta cuantos calzan.

Solo lectura: no cambia la fecha de ningun asiento ni crea nada.

Uso: docker compose exec -T web python scripts/djrun.py scripts/conciliacion_pagos_noviembre_vs_octubre.py
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from apps.bancos.models import TransaccionBancaria
from apps.contabilidad.models import MovimientoContable

CERO = Decimal("0")
DESDE, CORTE = date(2026, 1, 1), date(2026, 10, 31)
EXCLUIR_EXTRACTO = (
    "IMPTO GOBIERNO",
    "SERVICIO TRANSFERENCIA",
    "MANEJO",
    "COBRO IVA",
    "INTERESES",
    "PAGO PSE SIMPLE OI",
    "PAGO PSE IMPUESTO DIAN",
)


def efectivo_por_asiento(desde: date, hasta: date) -> list[dict]:
    filas = MovimientoContable.objects.filter(
        asiento__estado="APROBADO", asiento__fecha__gte=desde, asiento__fecha__lte=hasta
    ).values_list(
        "asiento_id",
        "asiento__fecha",
        "asiento__numero",
        "asiento__descripcion",
        "cuenta_codigo",
        "debe",
        "haber",
    )
    acum: dict[int, dict] = defaultdict(lambda: {"efectivo": CERO})
    for aid, fecha, numero, desc, codigo, debe, haber in filas:
        a = acum[aid]
        a["fecha"], a["numero"], a["desc"] = fecha, numero, (desc or "").strip()
        if (codigo or "").startswith("111005"):
            a["efectivo"] += (debe or CERO) - (haber or CERO)
    return [a for a in acum.values() if a["efectivo"]]


# ---- lado banco: enero a octubre, sin las categorias ya conciliadas
banco = [
    {"fecha": t.fecha, "valor": t.valor, "desc": (t.descripcion or "").strip()}
    for t in TransaccionBancaria.objects.filter(fecha__gte=DESDE, fecha__lte=CORTE)
    if not any(k in (t.descripcion or "").upper() for k in EXCLUIR_EXTRACTO)
]
# ---- lado libro: enero a octubre (lo ya contabilizado) y noviembre (lo sospechoso)
libro_oct = efectivo_por_asiento(DESDE, CORTE)
libro_nov = [a for a in efectivo_por_asiento(date(2026, 11, 1), date(2026, 11, 30))]

# Primero se descuenta del banco lo que ya calza con el libro de enero-octubre (valor exacto).
pendiente = list(banco)
por_valor: dict[Decimal, int] = defaultdict(int)
for a in libro_oct:
    por_valor[a["efectivo"]] += 1
restantes = []
for b in pendiente:
    if por_valor.get(b["valor"], 0) > 0:
        por_valor[b["valor"]] -= 1
    else:
        restantes.append(b)

print(f"Extracto ene-oct (bloque): {len(banco)} movimientos")
print(
    f"  sin pareja de valor en el libro ene-oct: {len(restantes)}, {sum((b['valor'] for b in restantes), CERO):,.2f}"
)
print(
    f"Pagos del libro fechados en noviembre: {len(libro_nov)}, {sum((a['efectivo'] for a in libro_nov), CERO):,.2f}\n"
)

# ---- cruce: pagos de noviembre contra movimientos del banco de ene-oct sin identificar
disponibles: dict[Decimal, list[dict]] = defaultdict(list)
for b in restantes:
    disponibles[b["valor"]].append(b)

calzan, no_calzan = [], []
for a in sorted(libro_nov, key=lambda x: x["fecha"]):
    cola = disponibles.get(a["efectivo"])
    if cola:
        calzan.append((a, cola.pop(0)))
    else:
        no_calzan.append(a)

suma_calzan = sum((a["efectivo"] for a, _b in calzan), CERO)
print(f"CALZAN con un movimiento del banco de ene-oct: {len(calzan)} pagos, {suma_calzan:,.2f}")
for a, b in calzan[:40]:
    print(
        f"  libro {a['fecha']} {a['numero']:<24} {a['efectivo']:>14,.2f}  <->  banco {b['fecha']}  {b['desc'][:34]}"
    )
print(f"\nNO calzan: {len(no_calzan)} pagos, {sum((a['efectivo'] for a in no_calzan), CERO):,.2f}")
