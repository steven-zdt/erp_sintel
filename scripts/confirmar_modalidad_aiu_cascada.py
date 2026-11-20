"""
Confirma una factura como IVA AIU por indicacion del usuario y actualiza en cascada lo que depende de ella
(pedido del usuario 2026-11-20: «valida la factura FST369, esta tambien es bajo AIU ... actualiza en cascada
todas las apps involucradas»).

- Facturas: `ModalidadIvaService.confirmar` (MANUAL, con fuente/referencia/motivo en el historial). La base gravable
  es la que DECLARA el XML (TaxableAmount); no se inventa una utilidad que el documento no trae.
- Ventas: la venta vinculada hereda `aplica_aiu` (lo hace el propio servicio).
- Contabilidad: el asiento vigente (aunque este APROBADO) recibe `base_iva` en su movimiento de IVA y el rotulo
  «(IVA AIU)» en la descripcion; debe/haber y estado NO cambian.
- Dashboard: se invalida la cache. DIAN (liquidacion/borradores) se calcula en vivo.

Uso (contenedor web):  python scripts/djrun.py [--revertir] scripts/confirmar_modalidad_aiu_cascada.py NUMERO
"""

import sys

from django.db import transaction
from django.db.models import Q

from apps.contabilidad.models import AsientoContable, MovimientoContable
from apps.facturas.models import Factura
from apps.facturas.services.aiu import evidencia_xml
from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

numero = sys.argv[1]
ROTULO = " (IVA AIU)"

with transaction.atomic():
    f = Factura.objects.select_for_update().get(numero=numero)
    xml = getattr(getattr(f, "anexos", None), "ubl_xml", None)
    ev = evidencia_xml(xml) if xml else None
    if not ev or not ev.get("nota_aiu") or not ev.get("base_gravable_iva"):
        sys.exit(f"{numero}: el XML no trae la nota AIU y su base gravable; no se confirma.")
    base = ev["base_gravable_iva"]
    print(f"Antes: {f.numero} modalidad={f.modalidad_iva} base={f.aiu_base_gravable}")

    # 1. Facturas (+ 2. Ventas via _sincronizar_venta)
    ModalidadIvaService.confirmar(
        f,
        modalidad=Factura.ModalidadIva.AIU,
        fuente="Indicacion del usuario del ERP (sesion de soporte 2026-11-20)",
        referencia=f"Nota del XML: «{ev.get('texto_nota', '')[:150]}»",
        motivo=(
            "El usuario confirma que la factura es un contrato AIU. Base gravable = la que declara el XML "
            f"({base}); el IVA cobrado ({f.impuestos}) no cambia."
        ),
        base_gravable=base,
    )
    f.refresh_from_db()
    print(f"Despues: {f.numero} modalidad={f.modalidad_iva} base={f.aiu_base_gravable}")
    venta = getattr(f, "venta_origen", None)
    if venta is not None:
        venta.refresh_from_db()
        print(f"Venta {venta.uuid}: aplica_aiu={venta.aplica_aiu}")

    # 3. Contabilidad
    for a in AsientoContable.objects.filter(
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=f.id,
        documento_origen_reversado=False,
    ):
        n = (
            MovimientoContable.objects.filter(asiento=a)
            .filter(Q(iva_generado__gt=0) | Q(iva_descontable__gt=0))
            .update(base_iva=base)
        )
        if ROTULO not in (a.descripcion or ""):
            AsientoContable.objects.filter(pk=a.pk).update(
                descripcion=(a.descripcion or "") + ROTULO
            )
        print(
            f"Asiento {a.numero} ({a.estado}): {n} movimiento(s) de IVA -> base_iva {base}; rotulo AIU"
        )

# 4. Dashboard
try:
    from apps.dashboard.services.business_service import DashboardBusinessService

    DashboardBusinessService.invalidar_cache()
    print("Cache del Dashboard invalidada.")
except Exception as exc:  # noqa: BLE001 - informativo
    print(f"No se pudo invalidar la cache del Dashboard: {exc}")
