"""Alinea la BD con las correcciones del plan v2: reglas de nomina, saldo mal ubicado y plantilla huerfana.

`seed_reglas_contables` usa `get_or_create`, asi que cambiar la cuenta en REGLAS_DEFECTO no corrige una BD ya
sembrada: hay que actualizarla aparte. Esto hace tres cosas:

1. **Reglas de nomina mal cruzadas.** El descuento de PENSION del empleado se acreditaba a 237006 "Aportes a Riesgos
   Laborales ARL" (la ARL la paga 100 % el empleador y en la planilla PILA va aparte) y la Caja de Compensacion a
   237010, que por su nombre es la de fondos de pensiones. Quedan: pension -> 237010, caja -> 237025.
2. **El saldo que quedo en la cuenta equivocada.** Lo que aun esta en 237006 por el descuento de pension se traslada
   a 237010 con un asiento de reclasificacion (no cambia el resultado: pasivo contra pasivo).
3. **Plantilla inactiva con lineas.** La plantilla de COMPRA id=11 esta inactiva pero conserva lineas: si alguien la
   reactiva, convive con la activa. Se le quitan las lineas.

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/alinear_reglas_y_plantillas.py
    docker compose exec -T web python scripts/djrun.py scripts/alinear_reglas_y_plantillas.py
"""

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    LineaPlantilla,
    MovimientoContable,
    PeriodoContable,
    PlantillaContable,
    ReglaContable,
)

CERO = Decimal("0")
FECHA = date(2026, 10, 31)
NUMERO = "ASI-20261031-PENSAFP"

# (tipo_transaccion, concepto, cuenta correcta, por que)
CORRECCIONES = [
    ("NOMINA_LIQUIDACION", "PENSION_EMPLEADO", "237010", "la pension del empleado no es ARL"),
    ("NOMINA_PAGO", "NOMINA_APORTE_PENSION", "237010", "la pension del empleado no es ARL"),
    ("NOMINA_PROVISION", "CAJA_COMPENSACION", "237025", "237010 es la de fondos de pensiones"),
]

print("1) REGLAS CONTABLES")
for tipo, concepto, correcta, motivo in CORRECCIONES:
    regla = ReglaContable.objects.filter(tipo_transaccion=tipo, concepto=concepto).first()
    if regla is None:
        print(f"  [NO EXISTE] {tipo}/{concepto}")
        continue
    if regla.cuenta_codigo == correcta:
        print(f"  [YA OK]     {tipo}/{concepto} -> {correcta}")
        continue
    if not CuentaContable.objects.filter(codigo=correcta, nivel=6).exists():
        print(f"  [FALTA LA CUENTA {correcta}] no se toca {tipo}/{concepto}")
        continue
    anterior = regla.cuenta_codigo
    regla.cuenta_codigo = correcta
    regla.save(update_fields=["cuenta_codigo", "updated_at"])
    print(f"  [CORREGIDA] {tipo}/{concepto}: {anterior} -> {correcta}  ({motivo})")

print("\n2) SALDO DE PENSION QUE QUEDO EN LA CUENTA DE ARL (237006)")
agregado = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", asiento__fecha__lte=FECHA, cuenta_codigo="237006"
).aggregate(debe=Sum("debe"), haber=Sum("haber"))
saldo = (agregado["haber"] or CERO) - (agregado["debe"] or CERO)
print(f"  Saldo de 237006 al {FECHA}: {saldo:,.2f}")
if saldo <= CERO:
    print("  Nada que trasladar.")
elif AsientoContable.objects.filter(numero=NUMERO).exists():
    print(f"  {NUMERO} ya existe: no se repite.")
else:
    referencia = (
        AsientoContable.objects.filter(estado="APROBADO", fecha__lte=FECHA)
        .exclude(tipo_comprobante_ref_id=None)
        .order_by("-fecha")
        .first()
    )
    with transaction.atomic():
        asiento = AsientoContable.objects.create(
            numero=NUMERO,
            fecha=FECHA,
            descripcion=(
                "[PLAN-V2] Reclasificacion: el descuento de pension del empleado estaba acreditado en 237006 "
                "'Aportes a Riesgos Laborales ARL' y pasa a 237010 'Aportes a Fondos de Pensiones AFP' (la ARL la "
                "paga 100% el empleador). No afecta el resultado"
            ),
            estado="APROBADO",
            tipo_comprobante_ref_id=referencia.tipo_comprobante_ref_id if referencia else None,
            aprobado_por_id=referencia.aprobado_por_id if referencia else None,
            periodo_contable=PeriodoContable.objects.filter(
                fecha_inicio__lte=FECHA, fecha_fin__gte=FECHA
            ).first(),
            debe_total=saldo,
            haber_total=saldo,
        )
        MovimientoContable.objects.bulk_create(
            [
                MovimientoContable(
                    asiento=asiento,
                    cuenta=CuentaContable.objects.get(codigo="237006", nivel=6),
                    cuenta_codigo="237006",
                    orden=1,
                    debe=saldo,
                    haber=CERO,
                    descripcion="Sale de la cuenta de ARL (no era ARL)",
                ),
                MovimientoContable(
                    asiento=asiento,
                    cuenta=CuentaContable.objects.get(codigo="237010", nivel=6),
                    cuenta_codigo="237010",
                    orden=2,
                    debe=CERO,
                    haber=saldo,
                    descripcion="Descuento de pension del empleado por pagar al fondo",
                ),
            ]
        )
    print(f"  [CREADO] {NUMERO}: 237006 D {saldo:,.2f} / 237010 C {saldo:,.2f}")

print("\n3) PLANTILLAS INACTIVAS QUE CONSERVAN LINEAS")
for p in PlantillaContable.objects.filter(activo=False):
    lineas = LineaPlantilla.objects.filter(plantilla=p)
    n = lineas.count()
    if not n:
        continue
    lineas.delete()
    print(f"  [LIMPIADA] id={p.id} {p.tipo_transaccion} '{p.nombre}': {n} lineas eliminadas")
else:
    print("  (revisadas)")

print("\n4) VERIFICACION")
for tipo, concepto, _correcta, _motivo in CORRECCIONES:
    regla = ReglaContable.objects.filter(tipo_transaccion=tipo, concepto=concepto).first()
    print(f"  {tipo}/{concepto} -> {regla.cuenta_codigo if regla else '(no existe)'}")
for codigo in ("237005", "237006", "237010", "237025"):
    agregado = MovimientoContable.objects.filter(
        asiento__estado="APROBADO", asiento__fecha__lte=FECHA, cuenta_codigo=codigo
    ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
    print(
        f"  {codigo} saldo al {FECHA}: "
        f"{(agregado['haber'] or CERO) - (agregado['debe'] or CERO):,.2f}"
    )
