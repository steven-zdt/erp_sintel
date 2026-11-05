"""
Correccion de 3 retenciones de renta (RETEFUENTE 5%) que nunca se practicaron en la
realidad: las 3 facturas de compra asociadas (FVE17300/228, FVE17753/257,
FVEL17003/263 -- proveedores SIMPLE RED ELECTRICOS Y TELECOMUNICACIONES SAS y MATRIX
TELCOM LTDA) ya estan PAGADAS por el valor COMPLETO de la factura (CuentasPagar:
valor_pagado == valor_total, saldo 0) -- SINTEL nunca le desconto nada al proveedor.
Ninguno de los 2 proveedores tiene `aplica_retefuente` activo hoy.

Decision del usuario (2026-11-05, pendiente DIAN (2) de memoria.md): "solo tener en
cuenta las retenciones que nos hicieron a SINTEL... el emisor SINTEL no realizo
ninguna retencion... aplica correcciones solo para facturas de compra que no haya
hecho retenciones". Los asientos 873-875 (aprobados el mismo dia, antes de este
hallazgo) registraban una cuenta RETEFUENTE por pagar (236540) y reducian el pasivo al
proveedor (233595) por ese monto -- contradice la realidad (factura pagada completa).

Correccion (sin alterar ni borrar ningun asiento aprobado -- se reversa con
contrapartida, como exige el modelo Pull):
1. Se marca cada Retencion (124, 125, 126) con `reversada=True` directo (NO se usa
   `RetencionesService.reversar_retencion()`: esa crea ademas una fila de reversal con
   monto NEGATIVO ligada por defecto al MISMO documento origen -- pensada para que una
   Nota Credito reversada reste de su propio total, no para "esta retencion nunca
   existio" sin NC de por medio; probado en seco: sin redirigir `documento_reversada_*`
   a otro documento, `total_retenciones_por_documento` queda en -monto en vez de 0,
   lo que descuadra el asiento nuevo por el doble del valor -- ver intento fallido
   `AsientoNoCuadradoError: DEBE=1127644.00 != HABER=1175024.00`, 1175024-1127644=47380
   = el monto exacto de esa retencion). Un `reversada=True` simple si da el 0 correcto
   en `total_retenciones_por_documento` (que ya filtra por ese campo). A partir de aqui
   `Factura.total_retencion_fuente` da 0 para las 3.
2. `Contabilizador().reversar_asiento()` sobre los 3 asientos (873, 874, 875): crea un
   asiento BORRADOR con las lineas invertidas (fecha de hoy) y se aprueba -- neto
   contable de las 2 vueltas (original + reversal) = 0 en las 4 cuentas.
3. Se marca el asiento ORIGINAL (873/874/875) con `documento_origen_reversado=True`
   (el metodo de arriba no lo hace solo) para liberar el slot unico por documento
   origen y permitir volver a contabilizar la factura.
4. Se reconstruye el DTO de la factura con `ExtractorFacturas()._mapear_factura_a_dto()`
   (ya lee retefuente=0 tras el paso 1) y se contabiliza con
   `Contabilizador().contabilizar()` -- nuevo asiento BORRADOR correcto (GASTO_GENERAL +
   IVA_DESCONTABLE = PASIVO_COMPRA_GASTO por el valor COMPLETO, sin linea RETEFUENTE) --
   se aprueba igual que los anteriores.

Uso (dentro del contenedor web, via `manage.py shell < archivo`, que no expone argv):
    python manage.py shell < scripts/corregir_retenciones_sin_practicar_compras.py
    CORREGIR_RETENCIONES_APLICAR=1 python manage.py shell < scripts/corregir_retenciones_sin_practicar_compras.py

Guardas de seguridad (aborta sin tocar nada si alguna no se cumple):
- Deben existir exactamente los 3 Retencion (ids 124, 125, 126), RETEFUENTE, 5.000%,
  reversada=False, naturaleza COMPRA.
- Cada asiento ligado (873, 874, 875) debe estar APROBADO, documento_origen_reversado=
  False, con exactamente 4 movimientos (GASTO_GENERAL, IVA_DESCONTABLE, RETEFUENTE,
  PASIVO_COMPRA_GASTO).
- Cada Factura debe tener su CuentasPagar con valor_pagado == valor_total (pagada
  completa, saldo 0) -- si no, la premisa "nunca se practico la retencion" no aplica y
  se aborta sin adivinar.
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
from apps.proveedores.models import CuentasPagar

APLICAR = os.environ.get("CORREGIR_RETENCIONES_APLICAR") == "1"

CASOS = [
    {"retencion_id": 124, "asiento_id": 875, "factura_id": 228},
    {"retencion_id": 125, "asiento_id": 874, "factura_id": 257},
    {"retencion_id": 126, "asiento_id": 873, "factura_id": 263},
]


from apps.contabilidad.models import Retencion  # noqa: E402

# --- Guardas ---
for caso in CASOS:
    retencion = Retencion.objects.filter(pk=caso["retencion_id"]).first()
    if not retencion:
        print(f"ABORTADO: no existe Retencion id={caso['retencion_id']}.")
        raise SystemExit(1)
    if (
        retencion.tipo != "RETEFUENTE"
        or retencion.porcentaje != Decimal("5.000")
        or retencion.reversada
        or retencion.naturaleza != "COMPRA"
    ):
        print(
            f"ABORTADO: Retencion {retencion.id} no coincide con el caso esperado "
            f"(tipo={retencion.tipo} porcentaje={retencion.porcentaje} reversada={retencion.reversada})."
        )
        raise SystemExit(1)

    asiento = (
        AsientoContable.objects.filter(pk=caso["asiento_id"])
        .prefetch_related("movimientos")
        .first()
    )
    if not asiento:
        print(f"ABORTADO: no existe AsientoContable id={caso['asiento_id']}.")
        raise SystemExit(1)
    if asiento.estado != "APROBADO" or asiento.documento_origen_reversado:
        print(
            f"ABORTADO: asiento {asiento.id} no esta APROBADO/activo "
            f"(estado={asiento.estado} reversado={asiento.documento_origen_reversado})."
        )
        raise SystemExit(1)
    conceptos = sorted(m.descripcion for m in asiento.movimientos.all())
    esperado = sorted(["GASTO_GENERAL", "IVA_DESCONTABLE", "RETEFUENTE", "PASIVO_COMPRA_GASTO"])
    if conceptos != esperado:
        print(
            f"ABORTADO: asiento {asiento.id} tiene lineas distintas a las esperadas: {conceptos}."
        )
        raise SystemExit(1)

    factura = Factura.objects.filter(pk=caso["factura_id"]).first()
    if not factura:
        print(f"ABORTADO: no existe Factura id={caso['factura_id']}.")
        raise SystemExit(1)
    cxp = CuentasPagar.objects.filter(factura_uuid=factura.uuid).first()
    if not cxp or cxp.valor_pagado != cxp.valor_total or cxp.saldo != Decimal("0.00"):
        print(
            f"ABORTADO: Factura {factura.numero} no esta pagada completa "
            f"(cxp={cxp.valor_pagado if cxp else 'sin CuentasPagar'}/{cxp.valor_total if cxp else '-'} "
            f"saldo={cxp.saldo if cxp else '-'}) -- la premisa no aplica, no se adivina."
        )
        raise SystemExit(1)

    caso["_retencion"] = retencion
    caso["_asiento"] = asiento
    caso["_factura"] = factura

print("Guardas OK para los 3 casos (228/FVE17300, 257/FVE17753, 263/FVEL17003).")

if not APLICAR:
    for caso in CASOS:
        f = caso["_factura"]
        print(
            f"  SIMULACION factura {f.numero}: se reversaria Retencion {caso['retencion_id']}, "
            f"se reversaria y recontabilizaria el asiento {caso['asiento_id']} sin linea RETEFUENTE "
            f"(monto total {f.total})."
        )
    print("SIMULACION -- nada escrito (fijar CORREGIR_RETENCIONES_APLICAR=1 para escribir).")
    raise SystemExit(0)

User = get_user_model()
perfil = PerfilCRUDService.perfil_de(User.objects.get(id=11))
contabilizador = Contabilizador()
servicio = ContabilidadBusinessService()
extractor = ExtractorFacturas()

with transaction.atomic():
    for caso in CASOS:
        retencion = caso["_retencion"]
        asiento_original = caso["_asiento"]
        factura = caso["_factura"]

        # 1. Reversar la retencion (deja de contar en total_retencion_fuente). Flip
        # directo, no RetencionesService.reversar_retencion() -- ver docstring.
        retencion.reversada = True
        retencion.notas = (
            retencion.notas
            + (" | " if retencion.notas else "")
            + "Reversada 2026-11-05: nunca se practico en la realidad "
            "(factura pagada completa al proveedor, sin descuento)."
        )
        retencion.save(update_fields=["reversada", "notas"])
        print(f"  Retencion {retencion.id} marcada reversada=True.")

        # 2. Reversar el asiento original (contrapartida, fecha de hoy) y aprobarla
        asiento_reversal = contabilizador.reversar_asiento(asiento_original)
        servicio.aprobar_asiento(asiento_reversal.id, aprobado_por=perfil)
        print(f"  Asiento {asiento_original.id} reversado -> {asiento_reversal.id} (APROBADO).")

        # 3. Liberar el slot unico por documento origen
        asiento_original.documento_origen_reversado = True
        asiento_original.save(update_fields=["documento_origen_reversado"])

        # 4. Recontabilizar la factura (ya sin retencion) y aprobar
        factura.refresh_from_db()
        dto = extractor._mapear_factura_a_dto(factura, {}, {})
        asiento_nuevo = contabilizador.contabilizar(dto)
        servicio.aprobar_asiento(asiento_nuevo.id, aprobado_por=perfil)
        print(
            f"  Factura {factura.numero}: nuevo asiento correcto {asiento_nuevo.id} (APROBADO), sin RETEFUENTE."
        )

print("APLICADO.")
