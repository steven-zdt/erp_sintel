"""
G6-02 (auditoria UI/UX 2026-11-07): cobros HISTORICOS de clientes.

Los cobros de clientes nunca generaron asiento (no existia el detalle fechado `PagoCliente` ni su
extractor), asi que la caja quedaba en negativo y las cuentas por cobrar contables no bajaban
cuando el cliente pagaba. Cada Cartera ya trae su acumulado `valor_pagado`; este script crea el
detalle que falta:

- Si hay movimientos bancarios conciliados contra la factura, un cobro por movimiento (origen
  BANCOS, con la fecha real del banco), acotado a lo que falta cubrir.
- El resto (lo que no tiene fecha real) se registra como cobro HISTORICO con la fecha de EMISION de
  la factura (decision del usuario 2026-11-07).
Todos con `contabilizar=True`. Es idempotente: solo cubre la diferencia entre `valor_pagado` y lo
ya registrado como PagoCliente.

Con CONTABILIZAR=1 ademas genera los asientos de esos cobros (ExtractorCobrosCliente; quedan en
BORRADOR) y con APROBAR=1 los aprueba (un ADMIN). Sin variables solo simula.

Uso (dentro del contenedor):
    python scripts/djrun.py --revertir scripts/cargar_cobros_historicos.py            # simulacion
    CARGAR_COBROS_APLICAR=1 CONTABILIZAR=1 APROBAR=1 python scripts/djrun.py scripts/cargar_cobros_historicos.py
"""

import os
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Sum

from apps.bancos.models import TransaccionBancaria
from apps.clientes.models import Cartera, PagoCliente
from apps.contabilidad.integracion.extractores.cobros_cliente import ExtractorCobrosCliente
from apps.contabilidad.models import AsientoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService

APLICAR = os.environ.get("CARGAR_COBROS_APLICAR") == "1"
CONTABILIZAR = os.environ.get("CONTABILIZAR") == "1"
APROBAR = os.environ.get("APROBAR") == "1"
CERO = Decimal("0.00")

plan = []  # (cartera, fecha, monto, origen)
for cartera in Cartera.objects.filter(valor_pagado__gt=0).order_by("id"):
    registrado = cartera.cobros.aggregate(s=Sum("monto"))["s"] or CERO
    falta = cartera.valor_pagado - registrado
    if falta <= CERO:
        continue
    if cartera.factura_uuid:
        movimientos = TransaccionBancaria.objects.filter(
            factura_uuid=cartera.factura_uuid, conciliado=True, valor__gt=0
        ).order_by("fecha", "id")
        for mov in movimientos:
            if falta <= CERO:
                break
            monto = min(mov.valor, falta)
            plan.append((cartera, mov.fecha, monto, "BANCOS"))
            falta -= monto
    if falta > CERO:
        plan.append((cartera, cartera.fecha_emision, falta, "HISTORICO"))

total = sum((p[2] for p in plan), CERO)
print(f"Cobros a crear: {len(plan)} por ${total} en {len({p[0].id for p in plan})} carteras")
for cartera, fecha, monto, origen in plan[:40]:
    print(f"  {cartera.numero_factura:12} {fecha} ${monto:>14} {origen}")
if len(plan) > 40:
    print(f"  ... y {len(plan) - 40} mas")

if not APLICAR:
    print("SIMULACION -- nada escrito (CARGAR_COBROS_APLICAR=1 para escribir).")
    raise SystemExit(0)

with transaction.atomic():
    for cartera, fecha, monto, origen in plan:
        PagoCliente.objects.create(
            cartera=cartera,
            fecha=fecha,
            monto=monto,
            origen=origen,
            observaciones="Cobro historico (G6-02)",
            contabilizar=True,
        )
    print(f"Creados {len(plan)} cobros.")
    if CONTABILIZAR:
        antes = set(AsientoContable.objects.values_list("id", flat=True))
        res = ExtractorCobrosCliente().contabilizar_pendientes()
        print("Contabilizacion:", {k: v for k, v in res.items() if k != "errores"}, res["errores"])
        if res["errores"]:
            raise SystemExit("ABORTADO: errores al contabilizar; se revierte todo.")
        nuevos = AsientoContable.objects.exclude(id__in=antes)
        print(f"Asientos nuevos (BORRADOR): {nuevos.count()}")
        if APROBAR:
            perfil = PerfilCRUDService.perfil_de(
                get_user_model().objects.filter(rol="ADMIN").order_by("id").first()
            )
            servicio = ContabilidadBusinessService()
            for asiento in nuevos:
                servicio.aprobar_asiento(asiento.id, aprobado_por=perfil)
            print(f"Aprobados {nuevos.count()} asientos.")
print("LISTO.")
