"""
G4-01 / G6-01 (auditoria UI/UX 2026-11-07): correccion de datos de los pagos a NOTAS CREDITO de compra.

Una nota credito de compra reduce lo que se debe; nunca se paga. La carga historica les creo una
CuentasPagar PAGADA y un PagoProveedor a cada una (5 NC: NC21076, C107592966, C107591967, NC14914,
NC20465 -- $4.005.608,78 en total) y el extractor de pagos los contabilizo (asiento de cancelacion
contra el banco). El codigo ya no lo permite (CxP/abonos/extractor excluyen las NC); este script
deshace lo que quedo:

1. Por cada PagoProveedor ligado a una NC de compra con asiento APROBADO vigente: reversa el asiento
   con `Contabilizador().reversar_asiento()` (contrapartida de hoy, se aprueba) y marca el original
   `documento_origen_reversado=True` (mismo patron de `corregir_retenciones_sin_practicar_compras.py`).
2. Marca el pago `contabilizar=False` (no se borra el historial; el extractor ya los ignora).

No toca CuentasPagar, Factura ni borra nada. Es solo de contabilidad.

Uso (dentro del contenedor, con scripts/djrun.py; --revertir deshace todo al final):
    python scripts/djrun.py --revertir scripts/corregir_pagos_a_notas_credito.py     # prueba
    CORREGIR_NC_APLICAR=1 python scripts/djrun.py scripts/corregir_pagos_a_notas_credito.py  # escribe

Guardas (aborta sin escribir si no se cumplen): periodo contable de hoy abierto, y cada asiento a
reversar APROBADO, no reversado y de tipo PagoProveedor.
"""

import os
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.models import AsientoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import PagoProveedor

APLICAR = os.environ.get("CORREGIR_NC_APLICAR") == "1"

notas = Factura.objects.filter(naturaleza="COMPRA", tipo="NC").values("uuid")
pagos = list(
    PagoProveedor.objects.filter(cuenta_pagar__factura_uuid__in=notas)
    .select_related("cuenta_pagar")
    .order_by("id")
)
print(f"Pagos ligados a notas credito de compra: {len(pagos)}")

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
    print("SIMULACION -- nada escrito (fijar CORREGIR_NC_APLICAR=1 para escribir).")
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
