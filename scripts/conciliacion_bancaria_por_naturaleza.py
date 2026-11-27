"""[PLAN-V2 E-1] Conciliacion del banco contra el libro POR NATURALEZA ECONOMICA, enero a octubre de 2026.

Por que asi: el libro agrupa varios movimientos del extracto en un solo asiento (y un cobro que entra en una sola
transferencia cubre varias facturas), y las fechas no coinciden (solo 6 de 275 dias cuadran). Emparejar uno a uno por
valor tampoco sirve. Lo que si concilia es la NATURALEZA: cada movimiento del extracto se clasifica por lo que dice
su propia descripcion, y cada movimiento del libro por la contrapartida de su asiento. Comparando categoria contra
categoria se ve exactamente donde esta la diferencia.

No crea ni modifica nada. Salida: reportes_estados/Conciliacion_bancaria_2026.md

Uso: docker compose exec -T web python scripts/djrun.py scripts/conciliacion_bancaria_por_naturaleza.py
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from apps.bancos.models import TransaccionBancaria
from apps.contabilidad.models import MovimientoContable

CERO = Decimal("0")
DESDE, HASTA = date(2026, 1, 1), date(2026, 10, 31)
SALIDA = Path("/app/reportes_estados/Conciliacion_bancaria_2026.md")

# Naturaleza segun la descripcion REAL del extracto de Bancolombia (no se supone: se lee).
REGLAS_EXTRACTO = [
    ("IMPTO GOBIERNO 4X1000", "Gravamen a los movimientos financieros (4x1000)"),
    ("SERVICIO TRANSFERENCIA", "Comisiones bancarias"),
    ("CUOTA DE MANEJO", "Comisiones bancarias"),
    ("CUOTA MANEJO", "Comisiones bancarias"),
    ("COMISION", "Comisiones bancarias"),
    ("INTERESES", "Intereses ganados"),
    ("PAGO PSE SIMPLE OI", "Seguridad social: operador PILA SIMPLE"),
    ("PAGO PSE IMPUESTO DIAN", "Impuestos DIAN"),
    ("PAGO PYME PROTEGIDO", "Seguros"),
    ("PAGO SV MOVISTAR", "Telefonia y comunicaciones"),
    ("PAGO PSE CAMARA DE COMERCIO", "Camara de Comercio"),
    ("PAGO PSE SIIGO", "Software y tecnologia"),
    ("REV TRANSFERENCIA", "Reverso de transferencia"),
    ("PAGO INTERBANC", "Recaudo de clientes"),
    ("PAGO DE PROV", "Recaudo de clientes"),
    ("PAGO NEQUI", "Recaudo de clientes"),
    ("RETIRO CAJERO", "Retiro en efectivo"),
    ("COMPRA EN", "Compra con tarjeta debito"),
    ("PAGO PSE", "Pago a proveedores por PSE"),
    ("TRANSFERENCIA CTA SUC VIRTUAL", "Transferencia desde sucursal virtual"),
    ("TRANSFERENCIA VIRTUAL", "Transferencia virtual (proveedores y nomina)"),
]

# Naturaleza del lado del LIBRO, por la contrapartida del asiento (prefijo de cuenta -> categoria).
REGLAS_LIBRO = [
    ("534005", "Gravamen a los movimientos financieros (4x1000)"),
    ("599545", "Comisiones bancarias"),
    ("421005", "Intereses ganados"),
    ("510568", "Seguridad social: operador PILA SIMPLE"),
    ("510570", "Seguridad social: operador PILA SIMPLE"),
    ("237005", "Seguridad social: operador PILA SIMPLE"),
    ("237006", "Seguridad social: operador PILA SIMPLE"),
    ("240405", "Impuestos DIAN"),
    ("219510", "Impuestos DIAN"),
    ("135505", "Impuestos DIAN"),
    ("240801", "Impuestos DIAN"),
    ("240802", "Impuestos DIAN"),
    ("135517", "Impuestos DIAN"),
    ("1305", "Recaudo de clientes"),
    ("2205", "Pago a proveedores"),
    ("2335", "Pago a proveedores"),
    ("1325", "Prestamos a socios"),
    ("1365", "Prestamos a trabajadores"),
    ("2505", "Nomina"),
    ("2510", "Nomina"),
    ("2515", "Nomina"),
    ("2370", "Seguridad social: operador PILA SIMPLE"),
    ("5", "Gastos pagados directamente"),
    ("6", "Costos pagados directamente"),
]


def naturaleza_extracto(descripcion: str) -> str:
    d = (descripcion or "").upper()
    for clave, etiqueta in REGLAS_EXTRACTO:
        if clave in d:
            return etiqueta
    return "Sin identificar en el extracto"


def naturaleza_libro(contrapartidas: list[str]) -> str:
    for prefijo, etiqueta in REGLAS_LIBRO:
        if any(c.startswith(prefijo) for c in contrapartidas):
            return etiqueta
    return "Sin identificar en el libro"


# ------------------------------------------------------------------ extracto
extracto: dict[str, list[Decimal]] = defaultdict(list)
for t in TransaccionBancaria.objects.filter(fecha__gte=DESDE, fecha__lte=HASTA):
    extracto[naturaleza_extracto(t.descripcion)].append(t.valor)

# ------------------------------------------------------------------ libro: la contrapartida de cada asiento de banco
movs = MovimientoContable.objects.filter(
    asiento__estado="APROBADO",
    asiento__fecha__gte=DESDE,
    asiento__fecha__lte=HASTA,
).values_list("asiento_id", "cuenta_codigo", "debe", "haber")
por_asiento: dict[int, list[tuple[str, Decimal, Decimal]]] = defaultdict(list)
for aid, codigo, debe, haber in movs:
    por_asiento[aid].append((codigo or "", debe or CERO, haber or CERO))

libro: dict[str, list[Decimal]] = defaultdict(list)
for lineas in por_asiento.values():
    efectivo = sum((d - h for c, d, h in lineas if c.startswith("111005")), CERO)
    if not efectivo:
        continue
    contrapartidas = [c for c, _d, _h in lineas if not c.startswith("111005")]
    libro[naturaleza_libro(contrapartidas)].append(efectivo)

# ------------------------------------------------------------------ comparacion
categorias = sorted(set(extracto) | set(libro))
filas = []
for cat in categorias:
    b = sum(extracto.get(cat, []), CERO)
    mv = sum(libro.get(cat, []), CERO)
    filas.append((cat, len(extracto.get(cat, [])), b, len(libro.get(cat, [])), mv, mv - b))

tot_b = sum(f[2] for f in filas)
tot_l = sum(f[4] for f in filas)

print(f"{'NATURALEZA':<46}{'n':>4}{'EXTRACTO':>18}{'n':>5}{'LIBRO':>18}{'DIFERENCIA':>18}")
for cat, nb, b, nl, mv, dif in sorted(filas, key=lambda f: -abs(f[5])):
    print(f"{cat:<46}{nb:>4}{b:>18,.2f}{nl:>5}{mv:>18,.2f}{dif:>18,.2f}")
print(f"\n{'TOTAL':<46}{'':>4}{tot_b:>18,.2f}{'':>5}{tot_l:>18,.2f}{tot_l - tot_b:>18,.2f}")

lineas_md = [
    "# Conciliación bancaria 2026 por naturaleza económica — cuenta 10800014844 (Bancolombia)",
    "",
    f"**Periodo:** {DESDE} a {HASTA}. **Generado:** {date.today()}. Informe de solo lectura.",
    "",
    "**Por qué así.** El libro agrupa varios movimientos del extracto en un solo asiento, y un cobro que entra en una",
    "sola transferencia cubre varias facturas. Además las fechas no coinciden: de 275 días solo 6 cuadran. Emparejar",
    "uno a uno por valor tampoco aísla nada. Lo que sí concilia es la **naturaleza**: cada movimiento del extracto se",
    "clasifica por lo que dice **su propia descripción**, y cada movimiento del libro por **la contrapartida de su",
    "asiento**. Comparando categoría contra categoría se ve dónde está la diferencia.",
    "",
    "## 1. Conciliación por naturaleza",
    "",
    "| Naturaleza | Mov. extracto | Extracto | Mov. libro | Libro | Diferencia |",
    "|---|---:|---:|---:|---:|---:|",
]
for cat, nb, b, nl, mv, dif in sorted(filas, key=lambda f: -abs(f[5])):
    lineas_md.append(f"| {cat} | {nb} | {b:,.2f} | {nl} | {mv:,.2f} | {dif:,.2f} |")
lineas_md.append(
    f"| **TOTAL** | | **{tot_b:,.2f}** | | **{tot_l:,.2f}** | **{tot_l - tot_b:,.2f}** |"
)

lineas_md += [
    "",
    "Una diferencia **positiva** significa que el libro registró más efectivo del que muestra el extracto en esa",
    "naturaleza; una **negativa**, que el extracto movió plata que el libro no registró.",
    "",
    "## 2. Detalle del extracto por naturaleza",
    "",
]
for cat in sorted(extracto, key=lambda c: -abs(sum(extracto[c], CERO))):
    lineas_md += [
        f"### {cat} — {len(extracto[cat])} movimientos, {sum(extracto[cat], CERO):,.2f}",
        "",
        "| Fecha | Valor | Descripción |",
        "|---|---:|---|",
    ]
    for t in TransaccionBancaria.objects.filter(fecha__gte=DESDE, fecha__lte=HASTA).order_by(
        "fecha"
    ):
        if naturaleza_extracto(t.descripcion) == cat:
            lineas_md.append(
                f"| {t.fecha} | {t.valor:,.2f} | {(t.descripcion or '').strip().replace('|', '/')[:64]} |"
            )
    lineas_md.append("")

SALIDA.write_text("\n".join(lineas_md) + "\n", encoding="utf-8")
print(f"\n[INFORME] {SALIDA}")
