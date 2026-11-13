"""
SOLO LECTURA. Ensayo del corte de saldos iniciales por ejercicio (2024 / 2025 / 2026) para hablar con el contador.
No escribe nada (correr con --revertir). Imprime Markdown.

Uso (contenedor web): python scripts/djrun.py --revertir scripts/ensayo_corte_saldos_por_anio.py
"""

import datetime as dt
from collections import defaultdict
from decimal import Decimal as D

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.test.utils import override_settings

from apps.clientes.models import Cartera, PagoCliente
from apps.contabilidad.integracion.extractores import _REGISTRO, _cargar
from apps.contabilidad.integracion.extractores.facturas import facturas_contabilizables
from apps.contabilidad.models import AsientoContable, MovimientoContable, PeriodoContable
from apps.core.corte_saldos import fecha_corte_saldos_iniciales, fecha_local
from apps.core.models import Ejercicio
from apps.empleados.models import Devengo
from apps.facturas.models import Factura, NotaCredito
from apps.gastos.models import DocumentoSoporte
from apps.inventario.models import MovimientoInventario
from apps.proveedores.models import CuentasPagar, PagoProveedor

ANIOS = (2024, 2025, 2026)


def m(v):
    return f"{D(v or 0):,.2f}"


def tabla(cab, filas):
    print("| " + " | ".join(cab) + " |")
    print("|" + "|".join("---" for _ in cab) + "|")
    for f in filas:
        print("| " + " | ".join(str(x) for x in f) + " |")
    print()


def anio_fecha(v):
    f = fecha_local(v)
    return f.year if f else None


print("# Ensayo del corte de saldos por ejercicio (solo lectura)\n")
print(
    f"Generado: {dt.date.today()} · corte vigente: **{fecha_corte_saldos_iniciales()}** (`CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES`)\n"
)

# ---------------- 1. Configuracion ----------------
print("## 1. Configuracion actual\n")
tabla(
    ["Ejercicio", "Estado", "Tratamiento", "Periodos contables", "Periodos CERRADOS"],
    [
        (
            e.anio,
            e.estado,
            e.tratamiento_contable,
            PeriodoContable.objects.filter(fecha_inicio__year=e.anio).count(),
            PeriodoContable.objects.filter(fecha_inicio__year=e.anio, estado="CERRADO").count(),
        )
        for e in Ejercicio.objects.order_by("anio")
    ],
)
corte = fecha_corte_saldos_iniciales()
apert = AsientoContable.objects.filter(documento_origen_id__isnull=True, fecha__lte=corte)
print("Asientos sin documento origen con fecha <= corte (apertura):")
for a in apert:
    print(
        f"- id {a.id} `{a.numero}` {a.fecha} {a.estado} periodo={a.periodo_contable_id} debe={m(a.debe_total)} haber={m(a.haber_total)}"
    )
print()
print("Lineas de la apertura:\n")
lineas = defaultdict(lambda: [D(0), D(0)])
for mv in MovimientoContable.objects.filter(asiento__in=apert).select_related("cuenta"):
    k = (
        mv.cuenta_codigo or (mv.cuenta.codigo if mv.cuenta_id else "?"),
        mv.cuenta.nombre if mv.cuenta_id else "",
    )
    lineas[k][0] += mv.debe
    lineas[k][1] += mv.haber
tabla(
    ["Cuenta", "Nombre", "Debe", "Haber"],
    [(k[0], k[1], m(v[0]), m(v[1])) for k, v in sorted(lineas.items())],
)

# ---------------- 2. Documentos por ejercicio ----------------
print("## 2. Documentos por ejercicio (fecha de negocio, zona Bogota)\n")
filas = []
por_fact = defaultdict(lambda: [0, D(0)])
for f in Factura.objects.only("fecha_emision", "naturaleza", "tipo", "estado", "total"):
    por_fact[(anio_fecha(f.fecha_emision), f.naturaleza or "SIN_NAT", f.tipo, f.estado)][0] += 1
    por_fact[(anio_fecha(f.fecha_emision), f.naturaleza or "SIN_NAT", f.tipo, f.estado)][1] += (
        f.total
    )
for k, v in sorted(por_fact.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
    filas.append((*k, v[0], m(v[1])))
print("**Facturas**\n")
tabla(["Año", "Naturaleza", "Tipo", "Estado", "Docs", "Total"], filas)

otros = []
for nombre, qs, campo, tot in (
    ("Gastos (DocumentoSoporte)", DocumentoSoporte.objects.filter(anulado=False), "fecha", "total"),
    ("Nomina (Devengo, por fecha_pago)", Devengo.objects.all(), "fecha_pago", None),
    ("Pagos a proveedor (fecha)", PagoProveedor.objects.all(), "fecha", "monto"),
    ("Cobros de clientes (fecha)", PagoCliente.objects.all(), "fecha", "monto"),
    (
        "Inventario (created_at: fecha de CARGA)",
        MovimientoInventario.objects.all(),
        "created_at",
        None,
    ),
    ("Cartera (fecha_emision)", Cartera.objects.all(), "fecha_emision", "valor_total"),
    ("CxP (fecha_emision)", CuentasPagar.objects.all(), "fecha_emision", "valor_total"),
):
    c = defaultdict(lambda: [0, D(0)])
    for o in qs.only(campo, *([tot] if tot else [])):
        a = anio_fecha(getattr(o, campo))
        c[a][0] += 1
        if tot:
            c[a][1] += getattr(o, tot) or 0
    for a in sorted(c, key=lambda x: (x is None, x)):
        otros.append((nombre, a, c[a][0], m(c[a][1]) if tot else "-"))
print("**Otros documentos**\n")
tabla(["Fuente", "Año", "Registros", "Valor"], otros)

# ---------------- 3. Asientos por ejercicio ----------------
print("## 3. Asientos APROBADO por año de su fecha\n")
filas = []
for a in ANIOS:
    qs = AsientoContable.objects.filter(estado="APROBADO", fecha__year=a)
    s = qs.aggregate(n=Count("id"), d=Sum("debe_total"), h=Sum("haber_total"))
    filas.append(
        (
            a,
            s["n"],
            m(s["d"]),
            m(s["h"]),
            "cuadra" if (s["d"] or 0) == (s["h"] or 0) else "DESCUADRA",
        )
    )
tabla(["Año", "Asientos", "Debe", "Haber", "Cuadre"], filas)

print(
    "**Fugas del corte** (asientos de documento con fecha <= corte, distintos de la apertura): ",
    end="",
)
fuga = AsientoContable.objects.filter(fecha__lte=corte, documento_origen_id__isnull=False).count()
print(f"**{fuga}**\n")

# ---------------- 4. Simulacion del corte ----------------
print("## 4. Que cambia segun el corte (simulacion, sin escribir)\n")
filas = []
for c in (dt.date(2024, 12, 31), dt.date(2025, 12, 31)):
    with override_settings(CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES=c.isoformat()):
        por = defaultdict(lambda: [0, D(0)])
        for f in facturas_contabilizables().only("fecha_emision", "total"):
            por[anio_fecha(f.fecha_emision)][0] += 1
            por[anio_fecha(f.fecha_emision)][1] += f.total
        notas = NotaCredito.objects.filter(
            factura__estado="ACEPTADA", fecha_emision__date__gt=c
        ).count()
        for a in sorted(por, key=lambda x: (x is None, x)):
            filas.append((c, "facturas FE contabilizables", a, por[a][0], m(por[a][1])))
        filas.append((c, "notas credito contabilizables", "todas", notas, "-"))
tabla(["Corte", "Concepto", "Año", "Docs", "Total"], filas)

print(
    "Pendientes de los 5 extractores (lo que el Pull intentaria contabilizar hoy), por año de su fecha:\n"
)
filas = []
for _app, _mod, _cls in _REGISTRO.values():
    inst = _cargar(_mod, _cls)()
    try:
        dtos = inst.extraer_pendientes()
    except Exception as e:  # solo informativo
        filas.append((type(inst).__name__, "ERROR", str(e)[:60], ""))
        continue
    por = defaultdict(int)
    for d in dtos:
        por[d.fecha.year] += 1
    if not por:
        filas.append((type(inst).__name__, "-", 0, "sin pendientes"))
    for a in sorted(por):
        existe = PeriodoContable.objects.filter(fecha_inicio__year=a).exists()
        filas.append(
            (
                type(inst).__name__,
                a,
                por[a],
                "periodos existen"
                if existe
                else "SIN periodos: falla al contabilizar (proteccion accidental)",
            )
        )
tabla(["Extractor", "Año", "Pendientes", "Nota"], filas)

# ---------------- 5. Cruces de borde del corte ----------------
print("## 5. Cruces de borde (documento de un año, movimiento en otro)\n")
filas = []
pp = PagoProveedor.objects.filter(fecha__year=2026, cuenta_pagar__fecha_emision__lte=corte)
filas.append(
    (
        "Pagos a proveedor 2026 de CxP emitidas hasta el corte",
        pp.count(),
        m(pp.aggregate(s=Sum("monto"))["s"]),
        "debita 2335/2205 sin credito en 2026 (el pasivo vive en la apertura)",
    )
)
pc = PagoCliente.objects.filter(fecha__year=2026, cartera__fecha_emision__lte=corte)
filas.append(
    (
        "Cobros 2026 de Cartera emitida hasta el corte",
        pc.count(),
        m(pc.aggregate(s=Sum("monto"))["s"]),
        "acredita 1305 sin debito en 2026 (el activo vive en la apertura)",
    )
)
nom = (
    Devengo.objects.filter(fecha_pago__year=2026, periodo__fecha_inicio__lte=corte)
    if hasattr(Devengo, "periodo")
    else Devengo.objects.none()
)
filas.append(
    (
        "Devengos pagados en 2026 de periodos hasta el corte",
        nom.count(),
        "-",
        "causacion en 2025 (apertura), pago en 2026 (D-C3)",
    )
)
inv = MovimientoInventario.objects.filter(created_at__date__gt=corte).count()
filas.append(
    (
        "Movimientos de inventario cargados despues del corte",
        inv,
        "-",
        "fecha contable = fecha de carga, no del hecho",
    )
)
tabla(["Cruce", "Registros", "Valor", "Lectura"], filas)

# ---------------- 6. Conciliacion apertura vs documentos de 2025 ----------------
print("## 6. Apertura vs documentos cargados de 2025 (sin asumir: solo diferencias)\n")
v25 = Factura.objects.filter(estado="ACEPTADA", fecha_emision__year=2025)
filas = []
for nat, etiqueta, cuentas in (
    ("VENTA", "Ventas 2025 (por cobrar)", ("130505",)),
    ("COMPRA", "Compras 2025 (por pagar)", ("220505", "233595")),
):
    qs = v25.filter(naturaleza=nat).exclude(tipo="NC")
    total = qs.aggregate(s=Sum("total"))["s"]
    por_estado = {
        e: (
            qs.filter(estado_pago=e).count(),
            qs.filter(estado_pago=e).aggregate(s=Sum("total"))["s"],
        )
        for e in qs.values_list("estado_pago", flat=True).distinct()
    }
    saldo_ap = D(0)
    for cod in cuentas:
        v = lineas.get((cod, next((k[1] for k in lineas if k[0] == cod), "")))
        if v:
            saldo_ap += (v[0] - v[1]) if nat == "VENTA" else (v[1] - v[0])
    filas.append(
        (
            etiqueta,
            qs.count(),
            m(total),
            {k: (v[0], m(v[1])) for k, v in por_estado.items()},
            m(saldo_ap),
            m(saldo_ap - (total or 0)),
        )
    )
tabla(
    [
        "Documento",
        "Docs 2025",
        "Total facturado 2025",
        "Por estado de pago",
        "Saldo en la apertura",
        "Apertura - facturado",
    ],
    filas,
)
print(
    "Lectura: el XML no dice si una factura se pago, asi que NO se asume cual esta pendiente; la relacion por tercero al 31-12-2025 (D-C2) es del contador.\n"
)

# ---------------- 7. Saldo acumulado por cuenta al inicio de 2026 ----------------
print("## 7. Saldo por cuenta del balance de prueba por ejercicio (APROBADO)\n")
cuentas = ("111005", "130505", "143505", "233595", "220505", "240802", "240801", "370505")
filas = []
for c in cuentas:
    fila = [c]
    for a in ANIOS:
        s = MovimientoContable.objects.filter(
            asiento__estado="APROBADO", asiento__fecha__year=a, cuenta_codigo=c
        ).aggregate(d=Sum("debe"), h=Sum("haber"))
        fila.append(m((s["d"] or 0) - (s["h"] or 0)))
    s = MovimientoContable.objects.filter(asiento__estado="APROBADO", cuenta_codigo=c).aggregate(
        d=Sum("debe"), h=Sum("haber")
    )
    fila.append(m((s["d"] or 0) - (s["h"] or 0)))
    filas.append(fila)
tabla(["Cuenta", "Neto 2024", "Neto 2025 (apertura)", "Neto 2026", "Acumulado"], filas)
print("Neto = debe - haber. Si cuenta_codigo esta vacio en algun movimiento, esa fila subestima.\n")
sin_cod = MovimientoContable.objects.filter(
    Q(cuenta_codigo="") | Q(cuenta_codigo__isnull=True)
).count()
print(f"Movimientos sin `cuenta_codigo` desnormalizado: {sin_cod}\n")
print(f"_(settings: TIME_ZONE={settings.TIME_ZONE})_")
