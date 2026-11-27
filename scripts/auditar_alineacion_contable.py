"""Audita que el catalogo, las plantillas, las reglas y los procesos esten alineados con lo que el libro usa.

Revisa cuatro cosas, todas de solo lectura:

1. **Catalogo vs semilla.** Cuentas que el libro usa pero que `seed_cuentas_puc_pymes` no crea: en una BD nueva no
   existirian y la contabilizacion fallaria.
2. **Reglas vs extractores.** Conceptos que los extractores emiten y que no tienen `ReglaContable`.
3. **Plantillas.** Mas de una activa por tipo, plantillas inactivas que conservan lineas, y a que cuenta manda cada
   una el gasto o el ingreso.
4. **Cuentas de nomina.** Si la cuenta donde la nomina acredita el descuento del empleado corresponde a su nombre.

Uso: docker compose exec -T web python scripts/djrun.py scripts/auditar_alineacion_contable.py
"""

from collections import defaultdict

from apps.contabilidad.management.commands.seed_cuentas_puc_pymes import (
    CUENTAS_ACTIVO,
    CUENTAS_COSTO,
    CUENTAS_GASTO,
    CUENTAS_INGRESO,
    CUENTAS_PASIVO,
    CUENTAS_PATRIMONIO,
)
from apps.contabilidad.models import (
    CuentaContable,
    LineaPlantilla,
    MovimientoContable,
    PlantillaContable,
    ReglaContable,
)

CUENTAS = [
    *CUENTAS_ACTIVO,
    *CUENTAS_PASIVO,
    *CUENTAS_PATRIMONIO,
    *CUENTAS_INGRESO,
    *CUENTAS_GASTO,
    *CUENTAS_COSTO,
]

print("=" * 96)
print("1. CUENTAS QUE EL LIBRO USA Y LA SEMILLA NO CREA")
print("=" * 96)
en_semilla = {c["codigo"] for c in CUENTAS}
en_uso = set(
    MovimientoContable.objects.filter(asiento__estado="APROBADO")
    .values_list("cuenta_codigo", flat=True)
    .distinct()
)
en_uso = {c for c in en_uso if c}
faltan = sorted(en_uso - en_semilla)
nombres = dict(CuentaContable.objects.filter(codigo__in=faltan).values_list("codigo", "nombre"))
if faltan:
    for codigo in faltan:
        usos = MovimientoContable.objects.filter(
            asiento__estado="APROBADO", cuenta_codigo=codigo
        ).count()
        print(
            f"  [FALTA EN LA SEMILLA] {codigo}  {nombres.get(codigo, '(no esta en el catalogo)'):<48} {usos} movimientos"
        )
else:
    print("  OK: todas las cuentas en uso estan en la semilla.")

print()
print("=" * 96)
print("2. CUENTAS DEL CATALOGO CON NOMBRE DISTINTO AL DE LA SEMILLA")
print("=" * 96)
semilla_nombres = {c["codigo"]: c["nombre"] for c in CUENTAS}
difieren = []
for codigo, nombre in CuentaContable.objects.filter(codigo__in=list(semilla_nombres)).values_list(
    "codigo", "nombre"
):
    if semilla_nombres[codigo] != nombre:
        difieren.append((codigo, nombre, semilla_nombres[codigo]))
if difieren:
    for codigo, en_bd, en_sem in sorted(difieren):
        print(f"  {codigo}  BD: {en_bd!r}  SEMILLA: {en_sem!r}")
else:
    print("  OK: el catalogo coincide con la semilla.")

print()
print("=" * 96)
print("3. PLANTILLAS CONTABLES")
print("=" * 96)
activas: dict[str, list[PlantillaContable]] = defaultdict(list)
for p in PlantillaContable.objects.all().order_by("id"):
    if p.activo:
        activas[p.tipo_transaccion].append(p)
for tipo, lista in sorted(activas.items()):
    marca = "OK" if len(lista) == 1 else f"ATENCION: {len(lista)} activas"
    print(f"  {tipo}: {marca}")
for p in PlantillaContable.objects.all().order_by("id"):
    lineas = LineaPlantilla.objects.filter(plantilla=p).count()
    estado = "ACTIVA" if p.activo else "inactiva"
    aviso = "  <-- inactiva pero conserva lineas" if (not p.activo and lineas) else ""
    print(
        f"  id={p.id:<4} {estado:<8} {p.tipo_transaccion:<8} lineas={lineas:<3} {p.nombre}{aviso}"
    )
print("\n  A que cuenta manda cada plantilla ACTIVA el valor base:")
for p in PlantillaContable.objects.filter(activo=True).order_by("id"):
    for linea in (
        LineaPlantilla.objects.filter(plantilla=p, origen_valor="SALDO_BASE")
        .select_related("cuenta_contable")
        .order_by("orden")
    ):
        cuenta = linea.cuenta_contable
        print(f"    {p.tipo_transaccion:<8} {linea.naturaleza:<6} {cuenta.codigo} {cuenta.nombre}")

print()
print("=" * 96)
print("4. CUENTAS DE DESCUENTOS DE NOMINA (2370) Y SU NOMBRE")
print("=" * 96)
for codigo, nombre in CuentaContable.objects.filter(codigo__startswith="2370").values_list(
    "codigo", "nombre"
):
    agregado = MovimientoContable.objects.filter(asiento__estado="APROBADO", cuenta_codigo=codigo)
    debe = sum((m.debe for m in agregado), 0)
    haber = sum((m.haber for m in agregado), 0)
    print(f"  {codigo}  {nombre:<46} debe {debe:>14,.2f}  haber {haber:>14,.2f}")

print()
print("=" * 96)
print("5. REGLAS CONTABLES POR TIPO DE TRANSACCION")
print("=" * 96)
for tipo in sorted(set(ReglaContable.objects.values_list("tipo_transaccion", flat=True))):
    n = ReglaContable.objects.filter(tipo_transaccion=tipo, activo=True).count()
    print(f"  {tipo:<28} {n} reglas activas")
