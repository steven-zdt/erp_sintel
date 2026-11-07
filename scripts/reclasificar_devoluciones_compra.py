"""
G6-05 (auditoria UI/UX 2026-11-07): las notas credito de compra acreditaban 617505 (clase 6) mientras
la compra original va al gasto 519595 (clase 5): costo negativo y utilidad bruta > ingresos.

1. Actualiza la regla `COMPRA_NOTA_CREDITO / DEVOLUCION_COMPRA` a 519595 (el seed usa get_or_create y
   no corrige una BD ya sembrada).
2. Reclasifica lo ya contabilizado con UN asiento de ajuste fechado HOY (los meses de las notas ya estan
   cerrados): DEBE 617505 / HABER 519595 por el saldo acreedor vigente de 617505. Se aprueba.
Idempotente: si el saldo de 617505 ya es 0 no crea nada.

    python scripts/djrun.py --revertir scripts/reclasificar_devoluciones_compra.py        # prueba
    RECLASIFICAR_APLICAR=1 python scripts/djrun.py scripts/reclasificar_devoluciones_compra.py
"""

import os
import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.contabilidad.models import AsientoContable, MovimientoContable, ReglaContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService

APLICAR = os.environ.get("RECLASIFICAR_APLICAR") == "1"
CERO = Decimal("0.00")

agg = MovimientoContable.objects.filter(
    cuenta_codigo="617505", asiento__estado="APROBADO"
).aggregate(d=Sum("debe"), h=Sum("haber"))
saldo = (agg["h"] or CERO) - (
    agg["d"] or CERO
)  # naturaleza debito: saldo acreedor = costo negativo
regla = ReglaContable.objects.get(
    tipo_transaccion="COMPRA_NOTA_CREDITO", concepto="DEVOLUCION_COMPRA"
)
print(f"Regla actual: {regla.cuenta_codigo}; saldo acreedor de 617505: ${saldo}")
if not APLICAR:
    print("SIMULACION -- nada escrito (RECLASIFICAR_APLICAR=1 para escribir).")
    raise SystemExit(0)

with transaction.atomic():
    regla.cuenta_codigo = "519595"
    regla.save(update_fields=["cuenta_codigo"])
    if saldo > CERO:
        hoy = timezone.localdate()
        servicio = ContabilidadBusinessService()
        perfil = PerfilCRUDService.perfil_de(
            get_user_model().objects.filter(rol="ADMIN").order_by("id").first()
        )
        from apps.contabilidad.integracion.contabilizador import Contabilizador

        periodo = Contabilizador()._resolver_periodo(hoy)
        asiento = AsientoContable.objects.create(
            fecha=hoy,
            numero=f"AJU-{hoy:%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
            descripcion="Reclasificacion G6-05: devoluciones en compras de 617505 al gasto 519595",
            periodo_contable=periodo,
            estado="BORRADOR",
        )
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta_codigo="617505",
            descripcion="Reclasificacion",
            debe=saldo,
            haber=CERO,
        )
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta_codigo="519595",
            descripcion="Reclasificacion",
            debe=CERO,
            haber=saldo,
        )
        servicio.aprobar_asiento(asiento.id, aprobado_por=perfil)
        print(f"Asiento {asiento.numero} aprobado por ${saldo}.")
print("LISTO.")
