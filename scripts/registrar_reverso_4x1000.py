"""[PLAN-V2 E-1] Registra el reverso del 4x1000 que el banco devolvio y el libro nunca recogio.

El extracto de 2026 trae 29 cobros de "IMPTO GOBIERNO 4X1000" por 130.231,01 y ademas un "REV IMPTO GOBIERNO 4X1000"
de +56.628,00: el banco cobro ese gravamen y luego lo devolvio. El libro registro los 130.231,01 completos en 534005
(coincide peso a peso con los cobros) pero no el reverso, asi que el gasto del periodo esta sobrestimado en 56.628,00
y el saldo del banco en el libro quedo por debajo del extracto en ese mismo valor.

    debito  111005 Moneda Nacional                        56.628,00
    credito 534005 Gravamen a los movimientos financieros  56.628,00

Reduce la perdida en 56.628,00. La evidencia es la linea del propio extracto, no una estimacion.

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/registrar_reverso_4x1000.py
    docker compose exec -T web python scripts/djrun.py scripts/registrar_reverso_4x1000.py
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.bancos.models import TransaccionBancaria
from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable

CERO = Decimal("0")
NUMERO = "ASI-REV4X1000-2026"

reverso = (
    TransaccionBancaria.objects.filter(descripcion__icontains="REV IMPTO GOBIERNO")
    .order_by("fecha")
    .first()
)
if reverso is None:
    raise SystemExit("No hay ninguna transaccion 'REV IMPTO GOBIERNO' en el extracto.")
if reverso.valor <= CERO:
    raise SystemExit(f"El reverso del extracto no es una entrada ({reverso.valor}).")
if AsientoContable.objects.filter(numero=NUMERO).exists():
    raise SystemExit(f"[OK] {NUMERO} ya existe: no se hace nada (idempotente).")

cobros = (
    TransaccionBancaria.objects.filter(descripcion__icontains="IMPTO GOBIERNO 4X1000")
    .exclude(descripcion__icontains="REV ")
    .aggregate(total=Sum("valor"))["total"]
    or CERO
)
libro = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", cuenta_codigo="534005"
).aggregate(debe=Sum("debe"), haber=Sum("haber"))
saldo_libro = (libro["debe"] or CERO) - (libro["haber"] or CERO)
print(f"Extracto: cobros de 4x1000 {cobros:,.2f}, reverso +{reverso.valor:,.2f} el {reverso.fecha}")
print(f"Libro 534005 antes: {saldo_libro:,.2f}")

referencia = (
    AsientoContable.objects.filter(estado="APROBADO", fecha__year=reverso.fecha.year)
    .exclude(tipo_comprobante_ref_id=None)
    .order_by("-fecha")
    .first()
)
if referencia is None:
    raise SystemExit("No hay un asiento aprobado de referencia para el tipo de comprobante.")

with transaction.atomic():
    asiento = AsientoContable.objects.create(
        numero=NUMERO,
        fecha=reverso.fecha,
        descripcion=(
            "[PLAN-V2 E-1] Reverso del gravamen a los movimientos financieros que el banco devolvio el "
            f"{reverso.fecha:%d/%m/%Y} ('REV IMPTO GOBIERNO 4X1000' en el extracto) y que el libro no habia "
            "recogido: el gasto estaba sobrestimado en ese valor"
        ),
        estado="APROBADO",
        tipo_comprobante_ref_id=referencia.tipo_comprobante_ref_id,
        aprobado_por_id=referencia.aprobado_por_id,
        debe_total=reverso.valor,
        haber_total=reverso.valor,
    )
    MovimientoContable.objects.bulk_create(
        [
            MovimientoContable(
                asiento=asiento,
                cuenta=CuentaContable.objects.get(codigo="111005", nivel=6),
                cuenta_codigo="111005",
                orden=1,
                debe=reverso.valor,
                haber=CERO,
                descripcion="Devolucion del 4x1000 por el banco",
            ),
            MovimientoContable(
                asiento=asiento,
                cuenta=CuentaContable.objects.get(codigo="534005", nivel=6),
                cuenta_codigo="534005",
                orden=2,
                debe=CERO,
                haber=reverso.valor,
                descripcion="Menor gasto por gravamen a los movimientos financieros",
            ),
        ]
    )

libro = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", cuenta_codigo="534005"
).aggregate(debe=Sum("debe"), haber=Sum("haber"))
print(f"Libro 534005 despues: {(libro['debe'] or CERO) - (libro['haber'] or CERO):,.2f}")
print(
    f"[CREADO] {asiento.numero} ({asiento.fecha}): 111005 D {reverso.valor:,.2f} / 534005 C {reverso.valor:,.2f}"
)
