"""[PLAN-V2 E-1b] Descarga los aportes del EMPLEADO que la PILA si remitio y que el libro nunca debito.

Que dicen las planillas de 2026 (SOP-10) frente al libro:

* La PILA de cada mes paga pension 16 % (empleador 12 % + empleado 4 %), salud 4 % (SOLO el empleado: el empleador
  esta exonerado por el regimen SIMPLE, art. 114-1 ET, y en la planilla "Aportes Salud" aparece justo por el 4 %),
  riesgos ARL (100 % empleador) y cajas de compensacion 4 % (100 % empleador).
* Los documentos soporte "OPERADOR PILA" contabilizaron **solo la parte del empleador** en 510568 y 510570, y eso
  esta BIEN: es el gasto de la empresa. Coincide con las planillas con diferencias de 100 a 200 pesos por redondeo.
* Lo que falta es el otro lado: la nomina descuenta al empleado salud y pension y los acredita en 237005 y 237006,
  pero esos pasivos NUNCA se debitaron, aunque la PILA si los remitio y el dinero salio del banco. Por eso 237005 y
  237006 crecen mes a mes y el saldo del banco en el libro queda por encima del extracto.

Este asiento debita el descuento de cada mes contra el banco, en la fecha en que se pago su planilla:

    debito  237005 Aportes a Seguridad Social EPS   (4 % de salud del empleado del mes)
    debito  237006 Aportes a Riesgos Laborales ARL  (4 % de pension del empleado; la cuenta esta MAL NOMBRADA)
    credito 111005 Moneda Nacional

NO toca el resultado: mueve un pasivo contra el banco. Se excluye ABRIL porque su planilla no esta (el archivo que
se recibio como abril es un duplicado del de mayo, misma planilla 1081690776 y misma fecha 04/05/2026).

Lo que queda abierto y NO se registra aqui (va a las excepciones del plan):
  * abril: 368.666,70 de descuento acreditado sin planilla que pruebe su remision;
  * el exceso de lo remitido sobre lo descontado (la PILA cotiza con un IBC de al menos un salario minimo, mayor que
    la base de la nomina): ~1.066.624,86 en los nueve meses, que seria costo adicional del empleador;
  * octubre: el documento soporte repitio las cifras de septiembre (514.700 + 140.200), cuando la planilla del
    05/10/2026 liquida 1.011.450 de empleador: faltan 356.550 de gasto;
  * junio: el libro registro 26.075 mas que la planilla.

Uso (contenedor web, BD real; dry-run primero, --revertir ANTES del archivo):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/descargar_aportes_empleado_pila.py
    docker compose exec -T web python scripts/djrun.py scripts/descargar_aportes_empleado_pila.py
"""

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.contabilidad.models import AsientoContable, CuentaContable, MovimientoContable

CERO = Decimal("0")
CUENTAS_EMPLEADO = ("237005", "237006")
BANCO = "111005"

# mes del descuento en la nomina -> (fecha en que se pago su planilla, numero de planilla).
# Tomado de los PDF de I:\erp_sintel_documentos\SOPORTES_PENDIENTES\SOP-10_PILA_planillas.
# Abril NO esta: su planilla no se ha recibido.
PLANILLAS = {
    (2026, 1): (date(2026, 1, 7), "1078470921"),
    (2026, 2): (date(2026, 2, 21), "1079108717"),
    (2026, 3): (date(2026, 3, 25), "1080697483"),
    (2026, 5): (date(2026, 5, 4), "1081690776"),
    (2026, 6): (date(2026, 6, 11), "1081726868"),
    (2026, 7): (date(2026, 7, 1), "1083158385"),
    (2026, 8): (date(2026, 8, 4), "1084147435"),
    (2026, 9): (date(2026, 9, 9), "1084988250"),
    (2026, 10): (date(2026, 10, 5), "1085689466"),
}

referencia = (
    AsientoContable.objects.filter(estado="APROBADO", fecha__year=2026)
    .exclude(tipo_comprobante_ref_id=None)
    .order_by("-fecha")
    .first()
)
if referencia is None:
    raise SystemExit("No hay un asiento aprobado de referencia para el tipo de comprobante.")

banco = CuentaContable.objects.get(codigo=BANCO, nivel=6)
cuentas = {c: CuentaContable.objects.get(codigo=c, nivel=6) for c in CUENTAS_EMPLEADO}

total_general = CERO
creados = 0
for (anio, mes), (pagado, planilla) in sorted(PLANILLAS.items()):
    numero = f"ASI-{pagado:%Y%m%d}-PILAEMP{mes:02d}"
    if AsientoContable.objects.filter(numero=numero).exists():
        print(f"[OMITIDO] {numero} ya existe")
        continue

    # Lo que la nomina de ESE mes acredito en las cuentas del empleado.
    montos: dict[str, Decimal] = {}
    for codigo in CUENTAS_EMPLEADO:
        agregado = MovimientoContable.objects.filter(
            asiento__estado="APROBADO",
            asiento__fecha__year=anio,
            asiento__fecha__month=mes,
            cuenta_codigo=codigo,
        ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
        monto = (agregado["haber"] or CERO) - (agregado["debe"] or CERO)
        if monto > CERO:
            montos[codigo] = monto
    total = sum(montos.values(), CERO)
    if total <= CERO:
        print(f"[OMITIDO] {anio}-{mes:02d}: la nomina no acredito descuentos del empleado")
        continue

    with transaction.atomic():
        asiento = AsientoContable.objects.create(
            numero=numero,
            fecha=pagado,
            descripcion=(
                f"[PLAN-V2 E-1b] Remision de los aportes del empleado de {anio}-{mes:02d} en la planilla PILA "
                f"{planilla} pagada el {pagado:%d/%m/%Y}: se descargan los descuentos de salud y pension que la "
                f"nomina acredito y que el libro nunca debito (no afecta el resultado)"
            ),
            estado="APROBADO",
            tipo_comprobante_ref_id=referencia.tipo_comprobante_ref_id,
            aprobado_por_id=referencia.aprobado_por_id,
            debe_total=total,
            haber_total=total,
        )
        lineas = [
            MovimientoContable(
                asiento=asiento,
                cuenta=cuentas[codigo],
                cuenta_codigo=codigo,
                orden=i,
                debe=monto,
                haber=CERO,
                descripcion=(
                    "Descuento de salud del empleado remitido en la PILA"
                    if codigo == "237005"
                    else "Descuento de pension del empleado remitido en la PILA (cuenta mal nombrada como ARL)"
                ),
            )
            for i, (codigo, monto) in enumerate(sorted(montos.items()), start=1)
        ]
        lineas.append(
            MovimientoContable(
                asiento=asiento,
                cuenta=banco,
                cuenta_codigo=BANCO,
                orden=len(lineas) + 1,
                debe=CERO,
                haber=total,
                descripcion=f"Pago de la planilla PILA {planilla}",
            )
        )
        MovimientoContable.objects.bulk_create(lineas)

    creados += 1
    total_general += total
    print(f"  {numero}  {pagado}  planilla {planilla}  {total:>12,.2f}")

print(f"\n[CREADOS] {creados} asientos por {total_general:,.2f}")
for codigo in CUENTAS_EMPLEADO:
    agregado = MovimientoContable.objects.filter(
        asiento__estado="APROBADO", asiento__fecha__lte=date(2026, 10, 31), cuenta_codigo=codigo
    ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
    saldo = (agregado["haber"] or CERO) - (agregado["debe"] or CERO)
    print(f"[SALDO al 31-oct] {codigo}: {saldo:,.2f}")
agregado = MovimientoContable.objects.filter(
    asiento__estado="APROBADO", asiento__fecha__lte=date(2026, 10, 31), cuenta_codigo=BANCO
).aggregate(debe=Sum("debe"), haber=Sum("haber"))
print(
    f"[BANCO al 31-oct] {(agregado['debe'] or CERO) - (agregado['haber'] or CERO):,.2f} (extracto 4.210.623,32)"
)
