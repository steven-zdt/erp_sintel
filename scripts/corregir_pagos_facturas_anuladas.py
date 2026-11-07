"""
G6-04 (auditoria UI/UX 2026-11-07): pagos de facturas de compra ANULADAS por nota credito TOTAL.

Una factura anulada por una nota credito que cubre todo su valor no se contabiliza (regla del
usuario), pero sus pagos (PagoProveedor) si tenian asiento: quedaba un debito al pasivo sin su
factura. El extractor de pagos ya los excluye; este script reversa los asientos APROBADOS que quedaron
(`Contabilizador().reversar_asiento()` + aprobacion, original con `documento_origen_reversado=True`)
y deja el pago con `contabilizar=False`. No borra nada ni toca CxP/Factura.

Uso (dentro del contenedor):
    python scripts/djrun.py --revertir scripts/corregir_pagos_facturas_anuladas.py
    CORREGIR_ANULADAS_APLICAR=1 python scripts/djrun.py scripts/corregir_pagos_facturas_anuladas.py
Guarda: cada asiento a reversar debe estar APROBADO (si no, aborta sin escribir).
"""

import os
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.models import AsientoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import PagoProveedor

APLICAR = os.environ.get("CORREGIR_ANULADAS_APLICAR") == "1"

notas = Factura.objects.filter(
    id__in=ExtractorFacturas._facturas_anuladas_por_notas(), naturaleza="COMPRA"
).values("uuid")
pagos = list(
    PagoProveedor.objects.filter(cuenta_pagar__factura_uuid__in=notas)
    .select_related("cuenta_pagar")
    .order_by("id")
)
print(f"Pagos de facturas de compra anuladas por NC total: {len(pagos)}")

plan = []
for pago in pagos:
    asiento = AsientoContable.objects.filter(
        documento_origen_app="proveedores",
        documento_origen_modelo="PagoProveedor",
        documento_origen_id=pago.id,
        documento_origen_reversado=False,
    ).first()
    if asiento is not None and (asiento.estado != "APROBADO"):
        print(f"ABORTADO: asiento {asiento.numero} del pago {pago.id} no esta APROBADO.")
        raise SystemExit(1)
    plan.append((pago, asiento))
    print(
        f"  pago {pago.id} {pago.cuenta_pagar.numero_factura} ${pago.monto} "
        f"-> {'reversar ' + asiento.numero if asiento else 'sin asiento'}"
    )

total = sum((p.monto for p, a in plan if a is not None), Decimal("0"))
print(f"Total contabilizado a reversar: ${total}")

if not APLICAR:
    print("SIMULACION -- nada escrito (fijar CORREGIR_ANULADAS_APLICAR=1 para escribir).")
    raise SystemExit(0)

User = get_user_model()
perfil = PerfilCRUDService.perfil_de(User.objects.filter(rol="ADMIN").order_by("id").first())
servicio = ContabilidadBusinessService()
contabilizador = Contabilizador()

with transaction.atomic():
    for pago, asiento in plan:
        if asiento is not None:
            reverso = contabilizador.reversar_asiento(asiento)
            servicio.aprobar_asiento(reverso.id, aprobado_por=perfil)
            asiento.documento_origen_reversado = True
            asiento.save(update_fields=["documento_origen_reversado"])
        pago.contabilizar = False
        pago.save(update_fields=["contabilizar"])
        print(f"  corregido pago {pago.id}")
print("LISTO.")
