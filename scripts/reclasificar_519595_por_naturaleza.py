"""[PLAN-V2 H-17] Saca de 519595 "Otros Gastos Diversos" los gastos cuya naturaleza es inequivoca.

La cuenta 519595 acumulaba 14.997.405,10 al 31-oct-2026 con gastos de naturalezas distintas. El catalogo de este ERP
ya agrupa el gasto por naturaleza (56 seguros, 57 servicios, 59 diversos...), asi que no hace falta crear cuentas: este
asiento mueve SOLO lo que la actividad del tercero identifica sin ambiguedad, por tercero y por su saldo real en el
libro al corte. Lo que queda en 519595 (telefonia, Camara de Comercio, supermercados, pinturas, ferreteria menor) se
deja ahi porque su cuenta de destino exige ver la factura: queda en la matriz de excepciones del plan.

No cambia el resultado del periodo: es una reclasificacion entre cuentas de gasto.

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/reclasificar_519595_por_naturaleza.py
    docker compose exec -T web python scripts/djrun.py scripts/reclasificar_519595_por_naturaleza.py
"""

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable

CERO = Decimal("0")
FECHA = date(2026, 10, 31)
ORIGEN = "519595"
NUMERO = "ASI-20261031-RECLNAT"
DESCRIPCION = (
    "[PLAN-V2 H-17] Reclasificacion de 519595 por naturaleza del gasto (seguros, vigilancia, mantenimiento de "
    "vehiculos, software y hosting, capacitacion y combustibles), segun la actividad de cada tercero"
)

# cuenta destino -> (concepto, [razon social del tercero tal como esta en el libro])
DESTINOS: list[tuple[str, str, list[str]]] = [
    (
        "569505",
        "Polizas de seguros",
        [
            "SEGUROS GENERALES SURAMERICANA S.A",
            "COMPAÑÍA MUNDIAL DE SEGUROS S.A.",
            "SEGUROS DEL ESTADO S.A.",
        ],
    ),
    (
        "570510",
        "Vigilancia y seguridad",
        ["ASSIS PRONTA SEGURIDAD SAS", "YOLINE SECURITY SAS"],
    ),
    (
        "575520",
        "Mantenimiento de vehiculos y motocicletas",
        [
            "INDUSTRIA COLOMBIANA DE MOTOCICLETAS YAMAHA S.A.S",
            "MUNDIAL DE REPUESTOS DE MOTOS S.A.S.",
        ],
    ),
    ("573505", "Licencias de software (SIIGO)", ["SIIGO S.A.S"]),
    ("573510", "Hosting y servicios en la nube", ["COLOMBIAHOSTING S.A.S."]),
    (
        "516005",
        "Cursos y seminarios del personal",
        ["INSTITUCION EDUCATIVA PARA EL TRABAJO Y DESARROLLO HUMANO CEA AUTOMAT SAS"],
    ),
    ("599515", "Combustibles y lubricantes", ["GRUPO EDS AUTOGAS S.A.S"]),
]


def saldo_en_origen(razon: str) -> Decimal:
    agregado = MovimientoContable.objects.filter(
        asiento__estado="APROBADO",
        asiento__fecha__lte=FECHA,
        cuenta_codigo=ORIGEN,
        tercero_razon_social=razon,
    ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
    return (agregado["debe"] or CERO) - (agregado["haber"] or CERO)


if AsientoContable.objects.filter(numero=NUMERO).exists():
    raise SystemExit(f"[OK] {NUMERO} ya existe: no se hace nada (idempotente).")

referencia = (
    AsientoContable.objects.filter(estado="APROBADO", fecha__lte=FECHA)
    .exclude(tipo_comprobante_ref_id=None)
    .order_by("-fecha")
    .first()
)
if referencia is None:
    raise SystemExit("No hay un asiento aprobado de referencia para el tipo de comprobante.")

origen = CuentaContable.objects.get(codigo=ORIGEN, nivel=6)
lineas: list[MovimientoContable] = []
total = CERO
faltan: list[str] = []
orden = 0

for codigo, concepto, terceros in DESTINOS:
    destino = CuentaContable.objects.filter(codigo=codigo, nivel=6).first()
    if destino is None:
        faltan.append(codigo)
        continue
    monto = sum((saldo_en_origen(razon) for razon in terceros), CERO)
    if monto <= CERO:
        print(f"[OMITIDO] {codigo} {concepto}: sin saldo en {ORIGEN} ({monto})")
        continue
    orden += 1
    lineas.append(
        MovimientoContable(
            cuenta=destino,
            cuenta_codigo=codigo,
            orden=orden,
            debe=monto,
            haber=CERO,
            descripcion=concepto,
        )
    )
    total += monto
    print(f"  {codigo} {concepto:<45} D {monto:>14,.2f}")

if faltan:
    raise SystemExit(f"Faltan cuentas en el catalogo: {faltan} (corra seed_cuentas_puc_pymes).")
if total <= CERO:
    raise SystemExit("Nada que reclasificar.")

with transaction.atomic():
    asiento = AsientoContable.objects.create(
        numero=NUMERO,
        fecha=FECHA,
        descripcion=DESCRIPCION,
        estado="APROBADO",
        tipo_comprobante_ref_id=referencia.tipo_comprobante_ref_id,
        aprobado_por_id=referencia.aprobado_por_id,
        debe_total=total,
        haber_total=total,
    )
    for linea in lineas:
        linea.asiento = asiento
    lineas.append(
        MovimientoContable(
            asiento=asiento,
            cuenta=origen,
            cuenta_codigo=ORIGEN,
            orden=orden + 1,
            debe=CERO,
            haber=total,
            descripcion="Sale de Otros Gastos Diversos (reclasificado por naturaleza)",
        )
    )
    MovimientoContable.objects.bulk_create(lineas)

print(
    f"\n[CREADO] {asiento.numero} id={asiento.id}: {ORIGEN} C {total:,.2f} contra {orden} cuentas"
)
queda = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", asiento__fecha__lte=FECHA, cuenta_codigo=ORIGEN
).aggregate(debe=Sum("debe"), haber=Sum("haber"))
restante = (queda["debe"] or CERO) - (queda["haber"] or CERO)
print(f"[QUEDA EN {ORIGEN} al {FECHA}] {restante:,.2f} (sin clasificar: ver excepciones del plan)")
