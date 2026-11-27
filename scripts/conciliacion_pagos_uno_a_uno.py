"""[PLAN-V2 E-1] Identifica, categoria por categoria, que pagos del extracto no estan en el libro.

Mejora sobre la conciliacion por naturaleza: cuando un asiento tiene VARIAS contrapartidas (p. ej. paga tres
facturas y una retencion), el efectivo se reparte entre ellas en proporcion a su importe, en vez de asignar todo el
asiento a una sola categoria. Asi la comparacion por categoria es exacta y la diferencia que queda es real.

Despues, para cada categoria con diferencia, lista los movimientos del extracto que no encuentran pareja en el libro
dentro de esa misma categoria (por valor, con tolerancia de fecha amplia).

No crea ni modifica nada. Salida: reportes_estados/Pagos_sin_identificar_2026.md

Uso: docker compose exec -T web python scripts/djrun.py scripts/conciliacion_pagos_uno_a_uno.py
"""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from apps.bancos.models import TransaccionBancaria
from apps.contabilidad.models import MovimientoContable

CERO = Decimal("0")
DESDE, HASTA = date(2026, 1, 1), date(2026, 10, 31)
SALIDA = Path("/app/reportes_estados/Pagos_sin_identificar_2026.md")

# ---- categorias comunes a los dos lados
PROVEEDORES = "Pago a proveedores"
NOMINA = "Nomina y prestaciones"
PILA = "Seguridad social (PILA)"
IMPUESTOS = "Impuestos"
SOCIOS = "Socios y trabajadores (prestamos)"
GASTOS = "Gastos y compras directas"
CLIENTES = "Recaudo de clientes"
BANCARIO = "Costos bancarios (4x1000, comisiones, intereses)"
OTROS = "Sin clasificar"

REGLAS_EXTRACTO = [
    ("IMPTO GOBIERNO", BANCARIO),
    ("SERVICIO TRANSFERENCIA", BANCARIO),
    # El extracto escribe la cuota de manejo de varias formas: "CUOTA MANEJO TRJ DEB 01 26",
    # "C MANEJO TARJ DEB 3103 10 26", "MANEJO TARJETA DEB 03 26".
    ("MANEJO", BANCARIO),
    ("COMISION", BANCARIO),
    ("COBRO IVA", BANCARIO),
    ("INTERESES", BANCARIO),
    ("PAGO PSE SIMPLE OI", PILA),
    ("PAGO PSE IMPUESTO DIAN", IMPUESTOS),
    ("PAGO PSE CAMARA DE COMERCIO", GASTOS),
    ("PAGO PYME PROTEGIDO", GASTOS),
    ("PAGO SV MOVISTAR", GASTOS),
    ("PAGO PSE SIIGO", GASTOS),
    ("COMPRA EN", GASTOS),
    ("RETIRO CAJERO", GASTOS),
    ("PAGO INTERBANC", CLIENTES),
    ("PAGO DE PROV", CLIENTES),
    ("PAGO NEQUI", CLIENTES),
    ("REV TRANSFERENCIA", PROVEEDORES),
    ("PAGO PSE", PROVEEDORES),
    ("TRANSFERENCIA", PROVEEDORES),
]

REGLAS_LIBRO = [
    ("534005", BANCARIO),
    ("599545", BANCARIO),
    ("421005", BANCARIO),
    ("510568", PILA),
    ("510570", PILA),
    ("2370", PILA),
    ("2404", IMPUESTOS),
    ("2408", IMPUESTOS),
    ("219510", IMPUESTOS),
    ("1355", IMPUESTOS),
    ("2368", IMPUESTOS),
    ("1305", CLIENTES),
    ("2205", PROVEEDORES),
    ("2335", PROVEEDORES),
    ("1330", PROVEEDORES),
    ("1325", SOCIOS),
    ("1365", SOCIOS),
    ("2355", SOCIOS),
    ("2505", NOMINA),
    ("2510", NOMINA),
    ("2515", NOMINA),
    ("5105", NOMINA),
    ("5", GASTOS),
    ("6", GASTOS),
    ("1", GASTOS),
]


def cat_extracto(descripcion: str) -> str:
    d = (descripcion or "").upper()
    for clave, etiqueta in REGLAS_EXTRACTO:
        if clave in d:
            return etiqueta
    return OTROS


def cat_libro(codigo: str) -> str:
    for prefijo, etiqueta in REGLAS_LIBRO:
        if codigo.startswith(prefijo):
            return etiqueta
    return OTROS


# ------------------------------------------------------------------ extracto
banco: dict[str, list[dict]] = defaultdict(list)
for t in TransaccionBancaria.objects.filter(fecha__gte=DESDE, fecha__lte=HASTA).order_by("fecha"):
    banco[cat_extracto(t.descripcion)].append(
        {"fecha": t.fecha, "valor": t.valor, "desc": (t.descripcion or "").strip()}
    )

# ------------------------------------------------------------------ libro, repartiendo el efectivo por contrapartida
filas = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", asiento__fecha__gte=DESDE, asiento__fecha__lte=HASTA
).values_list("asiento_id", "asiento__fecha", "asiento__numero", "cuenta_codigo", "debe", "haber")

por_asiento: dict[int, dict] = defaultdict(lambda: {"lineas": []})
for aid, fecha, numero, codigo, debe, haber in filas:
    a = por_asiento[aid]
    a["fecha"], a["numero"] = fecha, numero
    a["lineas"].append((codigo or "", debe or CERO, haber or CERO))

libro: dict[str, list[dict]] = defaultdict(list)
for a in por_asiento.values():
    efectivo = sum((d - h for c, d, h in a["lineas"] if c.startswith("111005")), CERO)
    if not efectivo:
        continue
    contra = [(c, (d - h)) for c, d, h in a["lineas"] if not c.startswith("111005")]
    # El efectivo es lo contrario de la suma de contrapartidas: se reparte en proporcion a cada una.
    peso_total = sum((abs(v) for _c, v in contra), CERO)
    if peso_total == CERO:
        libro[OTROS].append({"fecha": a["fecha"], "valor": efectivo, "numero": a["numero"]})
        continue
    asignado = CERO
    for i, (codigo, valor) in enumerate(contra):
        parte = (
            efectivo - asignado
            if i == len(contra) - 1
            else (efectivo * abs(valor) / peso_total).quantize(Decimal("0.01"))
        )
        asignado += parte
        if parte:
            libro[cat_libro(codigo)].append(
                {"fecha": a["fecha"], "valor": parte, "numero": a["numero"], "cuenta": codigo}
            )

# ------------------------------------------------------------------ comparacion
cats = sorted(set(banco) | set(libro))
print(f"{'CATEGORIA':<48}{'n':>4}{'EXTRACTO':>18}{'n':>5}{'LIBRO':>18}{'DIFERENCIA':>16}")
resumen = []
for c in cats:
    b = sum((x["valor"] for x in banco.get(c, [])), CERO)
    mv = sum((x["valor"] for x in libro.get(c, [])), CERO)
    resumen.append((c, len(banco.get(c, [])), b, len(libro.get(c, [])), mv, mv - b))
for c, nb, b, nl, mv, dif in sorted(resumen, key=lambda f: -abs(f[5])):
    print(f"{c:<48}{nb:>4}{b:>18,.2f}{nl:>5}{mv:>18,.2f}{dif:>16,.2f}")
tb = sum(f[2] for f in resumen)
tl = sum(f[4] for f in resumen)
print(f"\n{'TOTAL':<48}{'':>4}{tb:>18,.2f}{'':>5}{tl:>18,.2f}{tl - tb:>16,.2f}")

# ------------------------------------------------------------------ dentro de cada categoria, lo que no tiene pareja
md = [
    "# Pagos del extracto sin identificar en el libro — 2026 (enero a octubre)",
    "",
    f"**Cuenta:** 10800014844 Bancolombia. **Generado:** {date.today()}. Informe de solo lectura.",
    "",
    "**Método.** Cada movimiento del extracto se clasifica por su descripción y cada movimiento del libro por la",
    "contrapartida de su asiento; cuando un asiento tiene varias contrapartidas, el efectivo se **reparte entre ellas**",
    "en proporción a su importe. Luego, dentro de cada categoría, se buscan los valores del extracto que no aparecen",
    "en el libro (comparación de multiconjuntos de valores, sin mirar la fecha, porque el libro no usa la del banco).",
    "",
    "## 1. Conciliación por categoría",
    "",
    "| Categoría | Mov. extracto | Extracto | Mov. libro | Libro | Diferencia |",
    "|---|---:|---:|---:|---:|---:|",
]
for c, nb, b, nl, mv, dif in sorted(resumen, key=lambda f: -abs(f[5])):
    md.append(f"| {c} | {nb} | {b:,.2f} | {nl} | {mv:,.2f} | {dif:,.2f} |")
md.append(f"| **TOTAL** | | **{tb:,.2f}** | | **{tl:,.2f}** | **{tl - tb:,.2f}** |")

md += [
    "",
    "Diferencia negativa = el extracto movió plata que el libro no registró en esa categoría.",
    "",
    "## 2. Movimientos del extracto sin pareja de valor en el libro, por categoría",
    "",
]
total_sin = CERO
for c in cats:
    cb = Counter(x["valor"] for x in banco.get(c, []))
    cl = Counter(x["valor"] for x in libro.get(c, []))
    sobran = cb - cl
    if not sobran:
        continue
    pendientes = []
    for valor, veces in sobran.items():
        candidatos = [x for x in banco[c] if x["valor"] == valor]
        pendientes.extend(candidatos[-veces:])
    suma = sum((x["valor"] for x in pendientes), CERO)
    total_sin += suma
    md += [
        f"### {c} — {len(pendientes)} movimientos, {suma:,.2f}",
        "",
        "| Fecha | Valor | Descripción del extracto |",
        "|---|---:|---|",
    ]
    for x in sorted(pendientes, key=lambda y: y["fecha"]):
        md.append(f"| {x['fecha']} | {x['valor']:,.2f} | {x['desc'].replace('|', '/')[:62]} |")
    md.append("")

md += [f"**Suma de los movimientos sin pareja: {total_sin:,.2f}**", ""]
SALIDA.write_text("\n".join(md) + "\n", encoding="utf-8")
print(f"\nSuma de movimientos sin pareja de valor: {total_sin:,.2f}")
print(f"[INFORME] {SALIDA}")
