"""Completa las PlantillaContable activas VENTA/COMPRA con las lineas de IVA/retenciones faltantes,
para que el gate Fase 3 (apps/contabilidad/integracion/plantilla_builder.py) reproduzca EXACTAMENTE
el asiento que hoy produce el extractor de facturas.

Cuentas = las de la ReglaContable vigente (no inventadas):
  VENTA_FACTURA: RETEFUENTE->135515 (DEBE), RETEICA->135518 (DEBE). (RETEIVA 135517 DEBE ya existe.)
  COMPRA_GASTO : IVA_DESCONTABLE->240802 (DEBE), RETEFUENTE->236540 (HABER), RETEICA->236805 (HABER),
                 RETEIVA->236799 (HABER).

Idempotente: no agrega una linea cuyo origen_valor ya exista en la plantilla.

Uso (contenedor web, BD real):
    docker compose exec -T web python scripts/djrun.py scripts/completar_plantillas_venta_compra.py [--revertir]
"""

from decimal import Decimal

from apps.contabilidad.models import CuentaContable, LineaPlantilla
from apps.contabilidad.services.selectors import PlantillaContableSelector

LINEAS = {
    "VENTA": [
        ("RETEFUENTE", "DEBE", "135515"),
        ("RETEICA", "DEBE", "135518"),
    ],
    "COMPRA": [
        ("IVA_DESCONTABLE", "DEBE", "240802"),
        ("RETEFUENTE", "HABER", "236540"),
        ("RETEICA", "HABER", "236805"),
        ("RETEIVA", "HABER", "236799"),
    ],
}


def main():
    for motor, lineas in LINEAS.items():
        plantilla = PlantillaContableSelector.obtener_motor_plantilla(motor)
        if plantilla is None:
            print(f"[WARN] No hay PlantillaContable activa para {motor}; se omite.")
            continue
        existentes = set(plantilla.lineas.values_list("origen_valor", flat=True))
        max_orden = max([lp.orden for lp in plantilla.lineas.all()] or [0])
        print(
            f"\nPlantilla {motor} (id={plantilla.id}) — origenes existentes: {sorted(existentes)}"
        )
        for origen, naturaleza, codigo in lineas:
            if origen in existentes:
                print(f"   = {origen} ya existe, se omite")
                continue
            cuenta = CuentaContable.objects.filter(codigo=codigo).first()
            if cuenta is None:
                print(
                    f"   [ERROR] Cuenta {codigo} ({origen}) no existe en CuentaContable; se omite"
                )
                continue
            max_orden += 1
            LineaPlantilla.objects.create(
                plantilla=plantilla,
                cuenta_contable=cuenta,
                naturaleza=naturaleza,
                origen_valor=origen,
                porcentaje_aplicar=Decimal("100.00"),
                orden=max_orden,
                descripcion=f"{origen} (completado Fase 3)",
            )
            print(f"   + {origen} {naturaleza} -> {codigo} (orden {max_orden})")

    print("\nEstado final de las plantillas VENTA/COMPRA:")
    for motor in ("VENTA", "COMPRA"):
        plantilla = PlantillaContableSelector.obtener_motor_plantilla(motor)
        if plantilla:
            for lp in sorted(plantilla.lineas.all(), key=lambda x: x.orden):
                print(
                    f"   {motor} #{lp.orden} {lp.origen_valor} {lp.naturaleza} -> "
                    f"{lp.cuenta_contable.codigo}"
                )


main()
