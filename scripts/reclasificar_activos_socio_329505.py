"""[PLAN-V2 H-05] Los 62.195.284 de 329505 no son un aporte del socio: son bienes que ya eran de la empresa.

Los 43 asientos de noviembre de 2026 incorporaron herramientas (7.195.284), un vehiculo (40.000.000) y una
motocicleta (15.000.000) debitando PPE y acreditando 329505 "Activos entregados por el socio", dentro del superavit
de capital. Por decision del usuario (2026-11-24) los bienes YA ERAN DE LA EMPRESA y nunca se habian registrado: no
hubo aporte ni revaluacion, sino una OMISION DE ACTIVO de periodos anteriores. La Seccion 10 de NIIF para las Pymes
trata esa correccion contra resultados acumulados, no contra el resultado del periodo ni contra el patrimonio
aportado:
    debito  329505 Activos entregados por el socio   62.195.284
    credito 370505 Utilidades acumuladas             62.195.284

NO se tocan los 43 asientos originales (estan aprobados) ni las cuentas de PPE: el activo sigue reconocido por su
costo. QUEDA PENDIENTE y asi se revela: la fecha de adquisicion de cada bien y su depreciacion acumulada, que exigen
el soporte (SOP-05 y SOP-07). Sin esas fechas no se puede llevar el activo al saldo de apertura del 1-ene-2026 ni
calcular su depreciacion, por lo que los estados al 31-oct-2026 no incluyen estos bienes.

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/reclasificar_activos_socio_329505.py
    docker compose exec -T web python scripts/djrun.py scripts/reclasificar_activos_socio_329505.py
"""

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable

CERO = Decimal("0")
FECHA = date(2026, 11, 30)
NUMERO = "ASI-20261130-ACTSOCIO"
DESCRIPCION = (
    "[PLAN-V2 H-05] Correccion de error de periodos anteriores: los bienes registrados en 329505 'Activos entregados "
    "por el socio' ya eran de la empresa y no se habian reconocido (no es aporte ni revaluacion). Pendiente la fecha "
    "de adquisicion y la depreciacion acumulada de cada bien (SOP-05, SOP-07)"
)

if AsientoContable.objects.filter(numero=NUMERO).exists():
    raise SystemExit(f"[OK] {NUMERO} ya existe: no se hace nada (idempotente).")

agregado = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", asiento__fecha__lte=FECHA, cuenta_codigo="329505"
).aggregate(debe=Sum("debe"), haber=Sum("haber"))
saldo = (agregado["haber"] or CERO) - (agregado["debe"] or CERO)
if saldo <= CERO:
    raise SystemExit(
        f"329505 no tiene saldo credito al {FECHA} (saldo {saldo}): nada que reclasificar."
    )

referencia = (
    AsientoContable.objects.filter(estado="APROBADO", fecha__lte=FECHA)
    .exclude(tipo_comprobante_ref_id=None)
    .order_by("-fecha")
    .first()
)
if referencia is None:
    raise SystemExit("No hay un asiento aprobado de referencia para el tipo de comprobante.")

superavit = CuentaContable.objects.get(codigo="329505", nivel=6)
acumuladas = CuentaContable.objects.get(codigo="370505", nivel=6)

with transaction.atomic():
    asiento = AsientoContable.objects.create(
        numero=NUMERO,
        fecha=FECHA,
        descripcion=DESCRIPCION,
        estado="APROBADO",
        tipo_comprobante_ref_id=referencia.tipo_comprobante_ref_id,
        aprobado_por_id=referencia.aprobado_por_id,
        debe_total=saldo,
        haber_total=saldo,
    )
    MovimientoContable.objects.bulk_create(
        [
            MovimientoContable(
                asiento=asiento,
                cuenta=superavit,
                cuenta_codigo="329505",
                orden=1,
                debe=saldo,
                haber=CERO,
                descripcion="Se cancela el supuesto aporte del socio (no hubo aporte)",
            ),
            MovimientoContable(
                asiento=asiento,
                cuenta=acumuladas,
                cuenta_codigo="370505",
                orden=2,
                debe=CERO,
                haber=saldo,
                descripcion="Activos de la empresa no reconocidos en periodos anteriores (Seccion 10)",
            ),
        ]
    )

print(f"[CREADO] {asiento.numero} id={asiento.id}: 329505 D {saldo:,.2f} / 370505 C {saldo:,.2f}")
