"""[PLAN-V2 E-1] Aisla las partidas del extracto que el libro NO registro, y al contrario.

Las fechas del libro no coinciden con las del banco (solo 6 de 275 dias cuadran) y un asiento agrupa varios
movimientos del extracto, asi que comparar por dia no aisla nada. Aqui se comparan los dos lados como multiconjuntos
de VALORES en todo el periodo: un valor que aparece 3 veces en el extracto y 2 en el libro deja una partida sin
contabilizar. Eso neutraliza por completo el desfase de fechas.

Cada partida sin contabilizar se clasifica por la naturaleza que declara su propia descripcion en el extracto.

No crea ni modifica nada. Salida: reportes_estados/Partidas_no_contabilizadas_2026.md

Uso: docker compose exec -T web python scripts/djrun.py scripts/conciliacion_partidas_no_contabilizadas.py
"""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from apps.bancos.models import TransaccionBancaria
from apps.contabilidad.models import MovimientoContable

CERO = Decimal("0")
DESDE, HASTA = date(2026, 1, 1), date(2026, 10, 31)
SALIDA = Path("/app/reportes_estados/Partidas_no_contabilizadas_2026.md")


def naturaleza(descripcion: str, valor: Decimal) -> str:
    d = (descripcion or "").upper()
    for claves, etiqueta in [
        (("4X1000", "GMF", "IMPUESTO GOB"), "Gravamen a los movimientos financieros"),
        (
            ("CUOTA DE MANEJO", "COMISION", "SERVICIO DE TRANSFER", "CUOTA MANEJO"),
            "Comisiones bancarias",
        ),
        (("INTERES",), "Intereses"),
        (("PSE SIMPLE", "PSE IMPUESTO", "DIAN"), "Impuestos (DIAN / SIMPLE)"),
        (("PAGO SIMPLE", "PAGOSIMPLE", "PILA", "APORTE"), "Seguridad social (PILA)"),
        (
            ("PAGO DE PROV", "PAGO INTERBANC", "PAGO NEQUI", "ABONO INTERBANC"),
            "Recaudo de clientes",
        ),
        (("PAGO A ", "PAGO PROVEEDOR", "PROVEEDOR"), "Pago a proveedores"),
        (("COMPRA EN", "COMPRA "), "Compra con tarjeta o debito"),
        (("TRANSFERENCIA", "TRASLADO", "SUC VIRTUAL"), "Transferencia"),
        (("CONSIGNA", "DEPOSITO", "RECAUDO"), "Consignacion"),
        (("RETIRO", "CAJERO", "AVANCE"), "Retiro en efectivo"),
        (("NOMINA", "SALARIO"), "Nomina"),
    ]:
        if any(k in d for k in claves):
            return etiqueta
    return "Entrada sin identificar" if valor > 0 else "Salida sin identificar"


banco = [
    {
        "fecha": t.fecha,
        "valor": t.valor,
        "desc": (t.descripcion or "").strip(),
        "dcto": (t.dcto or "").strip(),
    }
    for t in TransaccionBancaria.objects.filter(fecha__gte=DESDE, fecha__lte=HASTA).order_by(
        "fecha"
    )
]
libro = []
for m in (
    MovimientoContable.objects.filter(
        asiento__estado="APROBADO",
        asiento__fecha__gte=DESDE,
        asiento__fecha__lte=HASTA,
        cuenta_codigo="111005",
    )
    .select_related("asiento")
    .order_by("asiento__fecha")
):
    valor = (m.debe or CERO) - (m.haber or CERO)
    if valor:
        libro.append(
            {
                "fecha": m.asiento.fecha,
                "valor": valor,
                "numero": m.asiento.numero,
                "desc": (m.asiento.descripcion or "").strip(),
            }
        )

cuenta_banco = Counter(b["valor"] for b in banco)
cuenta_libro = Counter(mv["valor"] for mv in libro)

# Cuantas veces cada valor queda sin pareja a cada lado.
sobran_banco = cuenta_banco - cuenta_libro
sobran_libro = cuenta_libro - cuenta_banco

sin_contabilizar: list[dict] = []
for valor, veces in sobran_banco.items():
    candidatos = [b for b in banco if b["valor"] == valor]
    sin_contabilizar.extend(candidatos[-veces:])

sin_banco: list[dict] = []
for valor, veces in sobran_libro.items():
    candidatos = [mv for mv in libro if mv["valor"] == valor]
    sin_banco.extend(candidatos[-veces:])

tot_sin_contabilizar = sum((b["valor"] for b in sin_contabilizar), CERO)
tot_sin_banco = sum((mv["valor"] for mv in sin_banco), CERO)
diferencia = sum((mv["valor"] for mv in libro), CERO) - sum((b["valor"] for b in banco), CERO)

grupos: dict[str, list[dict]] = defaultdict(list)
for b in sin_contabilizar:
    grupos[naturaleza(b["desc"], b["valor"])].append(b)

print(f"Diferencia total a explicar: {diferencia:,.2f}")
print(
    f"\nEn el EXTRACTO y NO en el libro: {len(sin_contabilizar)} partidas, {tot_sin_contabilizar:,.2f}"
)
for etiqueta, items in sorted(grupos.items(), key=lambda kv: -abs(sum(i["valor"] for i in kv[1]))):
    print(f"  {etiqueta:<42} {len(items):>4}  {sum(i['valor'] for i in items):>16,.2f}")
print(f"\nEn el LIBRO y NO en el extracto: {len(sin_banco)} partidas, {tot_sin_banco:,.2f}")
print(
    f"\nComprobacion: {tot_sin_banco:,.2f} - {tot_sin_contabilizar:,.2f} = {tot_sin_banco - tot_sin_contabilizar:,.2f}"
)

lineas = [
    "# Partidas sin contabilizar y partidas sin respaldo bancario — 2026 (enero a octubre)",
    "",
    f"**Cuenta:** 10800014844 Bancolombia. **Generado:** {date.today()}. Informe de solo lectura.",
    "",
    "**Método.** Las fechas del libro no coinciden con las del banco (solo 6 de 275 días cuadran) y un asiento agrupa",
    "varios movimientos del extracto. Por eso los dos lados se comparan como **multiconjuntos de valores** en todo el",
    "periodo: si un valor aparece tres veces en el extracto y dos en el libro, queda una partida sin contabilizar. Así",
    "el desfase de fechas no interfiere. La naturaleza se toma de **la descripción del extracto**.",
    "",
    "## 1. Resumen",
    "",
    "| Concepto | Partidas | Valor |",
    "|---|---:|---:|",
    f"| En el extracto y NO en el libro | {len(sin_contabilizar)} | {tot_sin_contabilizar:,.2f} |",
    f"| En el libro y NO en el extracto | {len(sin_banco)} | {tot_sin_banco:,.2f} |",
    f"| **Diferencia a explicar** | | **{diferencia:,.2f}** |",
    "",
    "## 2. Movimientos del extracto que el libro no registró, por naturaleza",
    "",
    "| Naturaleza declarada en el extracto | Partidas | Valor |",
    "|---|---:|---:|",
]
for etiqueta, items in sorted(grupos.items(), key=lambda kv: -abs(sum(i["valor"] for i in kv[1]))):
    lineas.append(f"| {etiqueta} | {len(items)} | {sum(i['valor'] for i in items):,.2f} |")

lineas += [
    "",
    "### Detalle",
    "",
    "| Fecha | Valor | Documento | Descripción del extracto | Naturaleza |",
    "|---|---:|---|---|---|",
]
for b in sorted(sin_contabilizar, key=lambda x: x["fecha"]):
    lineas.append(
        f"| {b['fecha']} | {b['valor']:,.2f} | {b['dcto'][:16]} | {b['desc'].replace('|', '/')[:62]} | {naturaleza(b['desc'], b['valor'])} |"
    )

lineas += [
    "",
    "## 3. Movimientos del libro sin respaldo en el extracto",
    "",
    "| Fecha | Valor | Comprobante | Descripción del asiento |",
    "|---|---:|---|---|",
]
for mv in sorted(sin_banco, key=lambda x: x["fecha"]):
    lineas.append(
        f"| {mv['fecha']} | {mv['valor']:,.2f} | {mv['numero']} | {mv['desc'].replace('|', '/')[:70]} |"
    )

SALIDA.write_text("\n".join(lineas) + "\n", encoding="utf-8")
print(f"\n[INFORME] {SALIDA}")
