"""[PLAN-V2 E-1] Conciliacion del banco contra el libro auxiliar 111005, enero a octubre de 2026.

El libro agrupa varios movimientos del extracto en un solo asiento y al contrario (un cobro que llega en una sola
transferencia cubre varias facturas), asi que emparejar uno a uno por valor no sirve. Este informe concilia por DIA:
compara el neto del extracto con el neto del libro cada dia, aisla los dias que no cuadran y muestra los dos lados
para que se vea la causa. Ademas clasifica cada movimiento del extracto por la naturaleza que declara su propia
descripcion.

No crea ni modifica nada: solo lee y escribe el informe.

Salida: reportes_estados/Conciliacion_bancaria_2026.md

Uso: docker compose exec -T web python scripts/djrun.py scripts/conciliacion_bancaria_transaccional.py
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


def clasificar(descripcion: str, valor: Decimal) -> str:
    """Naturaleza del movimiento segun lo que dice el EXTRACTO (no se supone: se lee su descripcion)."""
    d = (descripcion or "").upper()
    reglas = [
        (("4X1000", "GMF", "IMPUESTO GOB"), "Impuesto a los movimientos financieros"),
        (
            ("CUOTA DE MANEJO", "COMISION", "SERVICIO DE TRANSFER", "CUOTA MANEJO"),
            "Comisiones bancarias",
        ),
        (("INTERES",), "Intereses"),
        (
            ("PAGO SIMPLE", "PAGOSIMPLE", "OPERADOR PILA", "APORTE", "SEGURIDAD SOCIAL", "PILA"),
            "Seguridad social (PILA)",
        ),
        (("DIAN", "IMPUESTO"), "Impuestos nacionales o distritales"),
        (("NOMINA", "SALARIO"), "Nomina"),
        (("TRANSF", "TRASLADO", "PSE", "PAGO A", "ABONO A CUENTA"), "Transferencia o pago"),
        (("CONSIGNA", "DEPOSITO", "RECAUDO", "ABONO"), "Consignacion o recaudo"),
        (("RETIRO", "CAJERO", "AVANCE"), "Retiro en efectivo"),
    ]
    for claves, etiqueta in reglas:
        if any(k in d for k in claves):
            return etiqueta
    return "Entrada sin clasificar" if valor > 0 else "Salida sin clasificar"


# ------------------------------------------------------------------ datos
banco = [
    {
        "fecha": t.fecha,
        "valor": t.valor,
        "descripcion": (t.descripcion or "").strip(),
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
    if not valor:
        continue
    libro.append(
        {
            "fecha": m.asiento.fecha,
            "valor": valor,
            "numero": m.asiento.numero,
            "descripcion": (m.asiento.descripcion or "").strip(),
        }
    )

tot_banco = sum((b["valor"] for b in banco), CERO)
tot_libro = sum((mv["valor"] for mv in libro), CERO)
diferencia = tot_libro - tot_banco

# ------------------------------------------------------------------ comparacion por dia
dias_banco: dict[date, Decimal] = defaultdict(lambda: CERO)
dias_libro: dict[date, Decimal] = defaultdict(lambda: CERO)
for b in banco:
    dias_banco[b["fecha"]] += b["valor"]
for mv in libro:
    dias_libro[mv["fecha"]] += mv["valor"]

todos = sorted(set(dias_banco) | set(dias_libro))
dias_iguales = [d for d in todos if dias_banco[d] == dias_libro[d]]
dias_distintos = [d for d in todos if dias_banco[d] != dias_libro[d]]
solo_banco = [d for d in todos if d in dias_banco and d not in dias_libro]
solo_libro = [d for d in todos if d in dias_libro and d not in dias_banco]

# ------------------------------------------------------------------ naturaleza de TODO el extracto
grupos: dict[str, list[dict]] = defaultdict(list)
for b in banco:
    grupos[clasificar(b["descripcion"], b["valor"])].append(b)

print(f"Extracto: {len(banco)} movimientos en {len(dias_banco)} dias, neto {tot_banco:,.2f}")
print(f"Libro   : {len(libro)} movimientos en {len(dias_libro)} dias, neto {tot_libro:,.2f}")
print(f"DIFERENCIA A EXPLICAR: {diferencia:,.2f}\n")
print(f"Dias que cuadran exactamente: {len(dias_iguales)} de {len(todos)}")
print(
    f"Dias con diferencia: {len(dias_distintos)}  (solo extracto {len(solo_banco)}, solo libro {len(solo_libro)})"
)
print("\nComposicion del EXTRACTO por naturaleza (lo que declara su descripcion):")
for etiqueta, items in sorted(grupos.items(), key=lambda kv: -abs(sum(i["valor"] for i in kv[1]))):
    print(f"  {etiqueta:<42} {len(items):>4}  {sum(i['valor'] for i in items):>16,.2f}")

print("\nLos 15 dias con mayor diferencia:")
for d in sorted(dias_distintos, key=lambda x: -abs(dias_libro[x] - dias_banco[x]))[:15]:
    print(
        f"  {d}  banco {dias_banco[d]:>15,.2f}  libro {dias_libro[d]:>15,.2f}  dif {dias_libro[d] - dias_banco[d]:>15,.2f}"
    )

# ------------------------------------------------------------------ informe
lineas = [
    "# Conciliación bancaria 2026 — cuenta 10800014844 (Bancolombia)",
    "",
    f"**Periodo:** {DESDE} a {HASTA}. **Generado:** {date.today()}.",
    "",
    "**Método.** El libro agrupa varios movimientos del extracto en un solo asiento, y al contrario: un cobro que",
    "entra en una sola transferencia cubre varias facturas. Por eso no se emparejan uno a uno por valor, sino que se",
    "compara el **neto de cada día** y se aíslan los días que no cuadran. La naturaleza de cada movimiento del",
    "extracto se toma de **su propia descripción**, no de un supuesto. Informe de solo lectura.",
    "",
    "## 1. Resumen",
    "",
    "| Concepto | Movimientos | Días | Valor neto |",
    "|---|---:|---:|---:|",
    f"| Extracto bancario | {len(banco)} | {len(dias_banco)} | {tot_banco:,.2f} |",
    f"| Libro auxiliar 111005 | {len(libro)} | {len(dias_libro)} | {tot_libro:,.2f} |",
    f"| **Diferencia a explicar** | | | **{diferencia:,.2f}** |",
    "",
    f"- Días que cuadran exactamente: **{len(dias_iguales)}** de {len(todos)}.",
    f"- Días con diferencia: **{len(dias_distintos)}** ({len(solo_banco)} solo en el extracto, {len(solo_libro)} solo en el libro).",
    "",
    "## 2. Composición del extracto por naturaleza",
    "",
    "| Naturaleza declarada en el extracto | Movimientos | Valor |",
    "|---|---:|---:|",
]
for etiqueta, items in sorted(grupos.items(), key=lambda kv: -abs(sum(i["valor"] for i in kv[1]))):
    lineas.append(f"| {etiqueta} | {len(items)} | {sum(i['valor'] for i in items):,.2f} |")

lineas += [
    "",
    "## 3. Días con diferencia entre el extracto y el libro",
    "",
    "| Día | Neto extracto | Neto libro | Diferencia |",
    "|---|---:|---:|---:|",
]
for d in sorted(dias_distintos):
    lineas.append(
        f"| {d} | {dias_banco[d]:,.2f} | {dias_libro[d]:,.2f} | {dias_libro[d] - dias_banco[d]:,.2f} |"
    )

lineas += [
    "",
    "## 4. Detalle de los 20 días de mayor diferencia",
    "",
    "Se muestran los dos lados para que la causa quede a la vista.",
    "",
]
for d in sorted(dias_distintos, key=lambda x: -abs(dias_libro[x] - dias_banco[x]))[:20]:
    lineas += [
        f"### {d} — diferencia {dias_libro[d] - dias_banco[d]:,.2f}",
        "",
        "| Lado | Valor | Documento / comprobante | Descripción |",
        "|---|---:|---|---|",
    ]
    for b in [x for x in banco if x["fecha"] == d]:
        lineas.append(
            f"| Extracto | {b['valor']:,.2f} | {b['dcto'][:18]} | {b['descripcion'].replace('|', '/')[:70]} |"
        )
    for mv in [x for x in libro if x["fecha"] == d]:
        lineas.append(
            f"| Libro | {mv['valor']:,.2f} | {mv['numero']} | {mv['descripcion'].replace('|', '/')[:70]} |"
        )
    lineas.append("")

SALIDA.write_text("\n".join(lineas) + "\n", encoding="utf-8")
print(f"\n[INFORME] {SALIDA}")
