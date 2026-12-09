"""Auditoria (solo lectura) de los valores de cotizacion que usa Proyectos.

Para cada cotizacion (por defecto, las vinculadas a un proyecto; `--todas` revisa todas):
  1. Cada item: precio y subtotal = formula de la cotizacion (costo x (1 + utilidad %), cantidad x precio).
  2. La cabecera: `total_con_impuestos` guardado = total que da la formula unica (`CotizacionService.resumen`).
  3. Proyectos: `valor_antes_iva` que muestra el vinculo = total de la cotizacion - IVA.
  4. Presupuesto del proyecto (items origen COTIZACION) = items de la cotizacion (cantidad, costo, subtotal).

Uso: .venv\\Scripts\\python.exe scripts\\djrun.py scripts\\auditar_valores_cotizacion_proyecto.py [--todas]
No escribe nada.
"""

import sys
from decimal import Decimal

from apps.cotizaciones.models import Cotizacion, CotizacionItem
from apps.cotizaciones.services.business_service import CotizacionService
from apps.cotizaciones.services.item_service import CotizacionItemBusinessService as Items
from apps.proyectos.models import ItemPresupuestoProyecto, Proyecto
from apps.proyectos.services.cotizacion_planeacion_service import (
    ProyectoCotizacionPlaneacionService as Planeacion,
)

CENTAVO = Decimal("0.01")
TODAS = "--todas" in sys.argv

if TODAS:
    cotizaciones = Cotizacion.objects.all()
else:
    cotizaciones = Cotizacion.objects.filter(proyecto__isnull=False)
cotizaciones = cotizaciones.order_by("numero_cotizacion").distinct()

hallazgos = 0
revisadas = 0
for cot in cotizaciones:
    revisadas += 1
    problemas = []
    items = list(CotizacionItem.objects.filter(cotizacion=cot))
    for it in items:
        precio, subtotal = Items.calcular_precios(
            it.cantidad or Decimal(0),
            it.costo_unitario or Decimal(0),
            it.porcentaje_utilidad or Decimal(0),
        )
        if (
            abs(precio - (it.precio_unitario_venta or 0)) > CENTAVO
            or abs(subtotal - (it.subtotal_linea or 0)) > CENTAVO
        ):
            problemas.append(
                f"item '{(it.descripcion or '')[:30]}': guardado {it.subtotal_linea} vs formula {subtotal}"
            )
    resumen = CotizacionService.resumen(cot)
    if abs(resumen["total"] - (cot.total_con_impuestos or 0)) > CENTAVO:
        problemas.append(
            f"total guardado {cot.total_con_impuestos} vs formula {resumen['total']} (AIU={cot.aplica_aiu})"
        )
    proyecto = Proyecto.objects.filter(cotizacion=cot).first()
    if proyecto:
        mostrado = Decimal(
            Planeacion.obtener_resumen_cotizacion(proyecto)["cotizacion"]["valor_antes_iva"]
        )
        esperado = resumen["total"] - resumen["iva"]
        if abs(mostrado - esperado) > CENTAVO:
            problemas.append(
                f"Proyectos muestra valor antes de IVA {mostrado} vs cotizacion {esperado} (AIU={cot.aplica_aiu}"
                f", A/I/U {cot.porcentaje_aiu_admin}/{cot.porcentaje_aiu_imprevistos}/{cot.porcentaje_aiu_utilidad})"
            )
        presupuesto = {
            str(p.cotizacion_item_uuid): p
            for p in ItemPresupuestoProyecto.objects.filter(
                proyecto=proyecto, origen=ItemPresupuestoProyecto.Origen.COTIZACION
            )
        }
        if presupuesto:  # solo si ya se sincronizo
            for it in items:
                p = presupuesto.get(str(it.uuid))
                costo = (it.cantidad or 0) * (it.costo_unitario or 0)
                if p is None:
                    problemas.append(f"presupuesto sin el item '{(it.descripcion or '')[:30]}'")
                elif abs(p.subtotal - costo) > CENTAVO:
                    problemas.append(
                        f"presupuesto '{(it.descripcion or '')[:30]}': {p.subtotal} vs costo {costo}"
                    )
            sobran = set(presupuesto) - {str(i.uuid) for i in items}
            if sobran:
                problemas.append(
                    f"presupuesto con {len(sobran)} item(s) que ya no estan en la cotizacion"
                )
    if problemas:
        hallazgos += 1
        print(
            f"[!] {cot.numero_cotizacion} ({cot.estado})"
            + (f" -> proyecto '{proyecto.nombre}'" if proyecto else "")
        )
        for p in problemas:
            print("    -", p)

print(f"\nCotizaciones revisadas: {revisadas}; con diferencias: {hallazgos}")
