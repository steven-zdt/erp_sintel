"""[PLAN-V2 E-1] Identifica una por una las transferencias del extracto contra los asientos de pago del libro.

Un movimiento del banco no corresponde a un asiento: el libro agrupa varias transferencias en un solo asiento y un
solo cobro cubre varias facturas. Por eso el emparejamiento se hace en cuatro pasadas, siempre entre movimientos del
MISMO signo (un pago no se cruza con un recaudo):

  1. valor exacto, sin mirar la fecha (el libro no usa la del banco);
  2. un movimiento del BANCO contra la suma de varios asientos del libro cercanos en el tiempo;
  3. un asiento del LIBRO contra la suma de varios movimientos del banco cercanos;
  4. lo que sobra queda listado uno por uno: esa es la diferencia real.

La unidad del lado del libro es el EFECTIVO NETO DE CADA ASIENTO (la suma de sus lineas de 111005), porque es lo que
de verdad sale o entra al banco en ese comprobante.

No crea ni modifica nada. Salida: reportes_estados/Transferencias_identificadas_2026.md

Uso: docker compose exec -T web python scripts/djrun.py scripts/conciliacion_identificar_transferencias.py
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from itertools import combinations
from pathlib import Path

from apps.bancos.models import TransaccionBancaria
from apps.contabilidad.models import MovimientoContable

CERO = Decimal("0")
DESDE, HASTA = date(2026, 1, 1), date(2026, 10, 31)
VENTANA = 10  # dias de holgura para agrupar
MAX_GRUPO = 4  # cuantos movimientos puede sumar un grupo
SALIDA = Path("/app/reportes_estados/Transferencias_identificadas_2026.md")

# Categorias del extracto que NO entran aqui: ya quedaron conciliadas en 0,00 por separado.
EXCLUIR_EXTRACTO = (
    "IMPTO GOBIERNO",
    "SERVICIO TRANSFERENCIA",
    "MANEJO",
    "COBRO IVA",
    "INTERESES",
    "PAGO PSE SIMPLE OI",
    "PAGO PSE IMPUESTO DIAN",
)
# Cuentas del libro cuyos asientos ya quedaron conciliados (costos bancarios, impuestos DIAN y PILA).
EXCLUIR_LIBRO = (
    "534005",
    "599545",
    "421005",
    "510568",
    "510570",
    "2370",
    "2404",
    "2408",
    "219510",
    "1355",
)


def excluido_extracto(desc: str) -> bool:
    d = (desc or "").upper()
    return any(k in d for k in EXCLUIR_EXTRACTO)


# ------------------------------------------------------------------ lados
banco = [
    {"fecha": t.fecha, "valor": t.valor, "desc": (t.descripcion or "").strip(), "id": f"B{i}"}
    for i, t in enumerate(
        TransaccionBancaria.objects.filter(fecha__gte=DESDE, fecha__lte=HASTA).order_by("fecha")
    )
    if not excluido_extracto(t.descripcion)
]

filas = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", asiento__fecha__gte=DESDE, asiento__fecha__lte=HASTA
).values_list(
    "asiento_id",
    "asiento__fecha",
    "asiento__numero",
    "asiento__descripcion",
    "cuenta_codigo",
    "debe",
    "haber",
)

asientos: dict[int, dict] = defaultdict(lambda: {"efectivo": CERO, "cuentas": set()})
for aid, fecha, numero, desc, codigo, debe, haber in filas:
    a = asientos[aid]
    a["fecha"], a["numero"], a["desc"] = fecha, numero, (desc or "").strip()
    codigo = codigo or ""
    if codigo.startswith("111005"):
        a["efectivo"] += (debe or CERO) - (haber or CERO)
    else:
        a["cuentas"].add(codigo)

libro = [
    {
        "fecha": a["fecha"],
        "valor": a["efectivo"],
        "numero": a["numero"],
        "desc": a["desc"],
        "id": f"L{aid}",
    }
    for aid, a in asientos.items()
    if a["efectivo"] and not any(c.startswith(EXCLUIR_LIBRO) for c in a["cuentas"])
]

tb = sum((b["valor"] for b in banco), CERO)
tl = sum((mv["valor"] for mv in libro), CERO)
print(f"Banco (bloque de pagos y recaudos): {len(banco)} movimientos, {tb:,.2f}")
print(f"Libro (asientos de pago y recaudo): {len(libro)} asientos,    {tl:,.2f}")
print(f"Diferencia del bloque: {tl - tb:,.2f}\n")

pendiente_b = {b["id"]: b for b in banco}
pendiente_l = {mv["id"]: mv for mv in libro}
emparejado: list[tuple[str, list[dict], list[dict]]] = []


def quitar(ids_b, ids_l, etiqueta):
    emparejado.append((etiqueta, [pendiente_b[i] for i in ids_b], [pendiente_l[i] for i in ids_l]))
    for i in ids_b:
        pendiente_b.pop(i, None)
    for i in ids_l:
        pendiente_l.pop(i, None)


# ---- pasada 1: valor exacto
por_valor_l: dict[Decimal, list[str]] = defaultdict(list)
for mv in libro:
    por_valor_l[mv["valor"]].append(mv["id"])
for b in banco:
    cola = por_valor_l.get(b["valor"])
    while cola:
        cand = cola.pop()
        if cand in pendiente_l and b["id"] in pendiente_b:
            quitar([b["id"]], [cand], "valor exacto")
            break

print(f"Pasada 1 (valor exacto): {len(emparejado)} parejas")

# ---- pasada 2: un movimiento del banco = suma de varios asientos del libro
hechas = len(emparejado)
for b in list(pendiente_b.values()):
    if b["id"] not in pendiente_b:
        continue
    cands = [
        mv
        for mv in pendiente_l.values()
        if abs((mv["fecha"] - b["fecha"]).days) <= VENTANA and (mv["valor"] > 0) == (b["valor"] > 0)
    ][:16]
    encontrado = None
    for n in range(2, MAX_GRUPO + 1):
        for combo in combinations(cands, n):
            if sum((c["valor"] for c in combo), CERO) == b["valor"]:
                encontrado = combo
                break
        if encontrado:
            break
    if encontrado:
        quitar([b["id"]], [c["id"] for c in encontrado], f"1 banco = {len(encontrado)} asientos")
print(f"Pasada 2 (1 banco = varios asientos): {len(emparejado) - hechas} parejas")

# ---- pasada 3: un asiento del libro = suma de varios movimientos del banco
hechas = len(emparejado)
for mv in list(pendiente_l.values()):
    if mv["id"] not in pendiente_l:
        continue
    cands = [
        b
        for b in pendiente_b.values()
        if abs((b["fecha"] - mv["fecha"]).days) <= VENTANA and (b["valor"] > 0) == (mv["valor"] > 0)
    ][:16]
    encontrado = None
    for n in range(2, MAX_GRUPO + 1):
        for combo in combinations(cands, n):
            if sum((c["valor"] for c in combo), CERO) == mv["valor"]:
                encontrado = combo
                break
        if encontrado:
            break
    if encontrado:
        quitar([c["id"] for c in encontrado], [mv["id"]], f"{len(encontrado)} bancos = 1 asiento")
print(f"Pasada 3 (1 asiento = varios bancos): {len(emparejado) - hechas} parejas")

# ---- resultado
sb = sum((b["valor"] for b in pendiente_b.values()), CERO)
sl = sum((mv["valor"] for mv in pendiente_l.values()), CERO)
print("\nSIN IDENTIFICAR")
print(f"  Solo en el extracto: {len(pendiente_b):>4} movimientos  {sb:>16,.2f}")
print(f"  Solo en el libro:    {len(pendiente_l):>4} asientos     {sl:>16,.2f}")
print(f"  Diferencia residual: {sl - sb:,.2f}  (del bloque: {tl - tb:,.2f})")

md = [
    "# Identificación de las transferencias del extracto contra los asientos del libro — 2026",
    "",
    f"**Cuenta:** 10800014844 Bancolombia. **Periodo:** {DESDE} a {HASTA}. **Generado:** {date.today()}.",
    "Informe de solo lectura. Excluye las categorías ya conciliadas en 0,00 (costos bancarios, impuestos DIAN) y la PILA.",
    "",
    "**Método.** Cuatro pasadas, siempre entre movimientos del mismo signo: (1) valor exacto sin mirar la fecha;",
    f"(2) un movimiento del banco contra la suma de hasta {MAX_GRUPO} asientos dentro de {VENTANA} días;",
    "(3) un asiento contra la suma de varios movimientos del banco; (4) lo que sobra se lista uno por uno.",
    "La unidad del lado del libro es el **efectivo neto de cada asiento**, que es lo que de verdad mueve el banco.",
    "",
    "## 1. Resumen",
    "",
    "| Concepto | Movimientos | Valor |",
    "|---|---:|---:|",
    f"| Extracto (bloque de pagos y recaudos) | {len(banco)} | {tb:,.2f} |",
    f"| Libro (asientos de pago y recaudo) | {len(libro)} | {tl:,.2f} |",
    f"| **Diferencia del bloque** | | **{tl - tb:,.2f}** |",
    f"| Emparejados | {len(emparejado)} grupos | |",
    f"| Sin identificar, solo en el extracto | {len(pendiente_b)} | {sb:,.2f} |",
    f"| Sin identificar, solo en el libro | {len(pendiente_l)} | {sl:,.2f} |",
    f"| **Diferencia residual** | | **{sl - sb:,.2f}** |",
    "",
    "## 2. Movimientos del extracto que el libro no registró",
    "",
    "| Fecha | Valor | Descripción del extracto |",
    "|---|---:|---|",
]
for b in sorted(pendiente_b.values(), key=lambda x: x["fecha"]):
    md.append(f"| {b['fecha']} | {b['valor']:,.2f} | {b['desc'].replace('|', '/')[:64]} |")

md += [
    "",
    "## 3. Asientos del libro sin movimiento bancario que los respalde",
    "",
    "| Fecha | Valor | Comprobante | Descripción |",
    "|---|---:|---|---|",
]
for mv in sorted(pendiente_l.values(), key=lambda x: x["fecha"]):
    md.append(
        f"| {mv['fecha']} | {mv['valor']:,.2f} | {mv['numero']} | {mv['desc'].replace('|', '/')[:62]} |"
    )

md += ["", "## 4. Grupos emparejados por suma (pasadas 2 y 3)", ""]
for etiqueta, bs, ls in emparejado:
    if len(bs) + len(ls) > 2:
        md.append(
            f"- **{etiqueta}**: banco "
            + ", ".join(f"{x['fecha']} {x['valor']:,.2f}" for x in bs)
            + " ↔ libro "
            + ", ".join(f"{x['numero']} {x['valor']:,.2f}" for x in ls)
        )
md.append("")

SALIDA.write_text("\n".join(md) + "\n", encoding="utf-8")
print(f"\n[INFORME] {SALIDA}")
