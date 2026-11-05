"""
Correccion puntual de NC20465 (Factura id variable segun entorno, numero='NC20465', COMPRA):
su cabecera quedo doblada desde la importacion original (2026-10-26) y no tiene ningun
ItemFactura, pese a que el XML UBL guardado SI trae 1 linea real.

Hallazgo (2026-11-05, pendiente DIAN (5) de memoria.md): al reparsear el XML guardado con el
parser actual (`parse_to_dto`, ya corregido) se obtiene 1 sola linea -- subtotal 392.003,00,
IVA 74.480,57, total 466.483,57 -- pero `Factura.subtotal/impuestos/total` guarda exactamente
el DOBLE (784.006,00 / 148.961,14 / 932.967,14). `Factura.updated_at == created_at`: la
cabecera nunca se toco despues de crearse, el doblez viene de la importacion original (causa
exacta no determinada: el documento es un AttachedDocument con 2 ExternalReference, uno con el
CreditNote real y otro con un ApplicationResponse). La CuentasPagar de este documento (creada 2
dias despues) ya usa el valor CORRECTO y esta PAGADA con saldo 0 -- corregir la cabecera no
toca ningun pago real, solo la pone en consistencia con lo que ya se cobro/pago.

No hay ningun AsientoContable para esta Factura (no se ha contabilizado) -- verificado antes de
escribir este script.

Uso (dentro del contenedor web, via `manage.py shell < archivo`, que no expone argv -- el modo
se controla por variable de entorno):
    python manage.py shell < scripts/corregir_cabecera_item_nc20465.py                     # simulacion
    CORREGIR_NC20465_APLICAR=1 python manage.py shell < scripts/corregir_cabecera_item_nc20465.py  # escribe

Guardas de seguridad (aborta sin tocar nada si alguna no se cumple):
- Debe existir exactamente 1 Factura con numero='NC20465'.
- Debe tener 0 ItemFactura (si ya se corrigio, no se vuelve a tocar).
- El XML guardado debe reparsear a exactamente 1 linea.
- La cabecera actual debe ser exactamente 2x la linea reparseada (tolerancia 1 peso) --
  si no, no es el mismo caso y se aborta sin adivinar.
- No debe existir ningun AsientoContable para esta Factura (si ya se contabilizo con el valor
  doblado, corregir la cabecera por debajo del asiento aprobado seria peor que dejarlo: se aborta).
"""

import os
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura, ItemFactura
from services.document_parser.xml_parser.parser import parse_to_dto

APLICAR = os.environ.get("CORREGIR_NC20465_APLICAR") == "1"
TOLERANCIA = Decimal("1.00")
CENT = Decimal("0.01")


def _q(v):
    return Decimal(str(v)).quantize(CENT, rounding=ROUND_HALF_UP)


facturas = list(Factura.objects.filter(numero="NC20465"))
if len(facturas) != 1:
    print(f"ABORTADO: se esperaba 1 Factura numero=NC20465, se encontraron {len(facturas)}.")
    raise SystemExit(1)
factura = facturas[0]

if ItemFactura.objects.filter(factura=factura).exists():
    print(f"ABORTADO: la Factura {factura.id} ya tiene ItemFactura -- ya no es el caso descrito.")
    raise SystemExit(1)

if not hasattr(factura, "anexos") or not getattr(factura.anexos, "ubl_xml", None):
    print(f"ABORTADO: la Factura {factura.id} no tiene XML guardado (FacturaAnexos.ubl_xml).")
    raise SystemExit(1)

dto = parse_to_dto(factura.anexos.ubl_xml.encode("utf-8"), f"{factura.numero}.xml")
lineas = dto.get("items") or []
if len(lineas) != 1:
    print(f"ABORTADO: el XML reparseado dio {len(lineas)} lineas, se esperaba exactamente 1.")
    raise SystemExit(1)
linea = lineas[0]

nuevo_subtotal = _q(linea["subtotal"])
nuevo_iva = _q(linea["valor_iva"])
nuevo_total = _q(linea["total"])

cab_subtotal = _q(factura.subtotal or 0)
cab_impuestos = _q(factura.impuestos or 0)
cab_total = _q(factura.total or 0)

if (
    abs(cab_subtotal - nuevo_subtotal * 2) > TOLERANCIA
    or abs(cab_total - nuevo_total * 2) > TOLERANCIA
):
    print(
        f"ABORTADO: la cabecera actual (subtotal={cab_subtotal}, total={cab_total}) no es "
        f"2x la linea reparseada (subtotal={nuevo_subtotal}, total={nuevo_total}) -- no es el "
        "mismo caso ya diagnosticado, no se adivina."
    )
    raise SystemExit(1)

if AsientoContable.objects.filter(
    documento_origen_app="facturas",
    documento_origen_modelo="Factura",
    documento_origen_id=factura.id,
).exists():
    print(f"ABORTADO: ya existe un AsientoContable para la Factura {factura.id}, no se corrige.")
    raise SystemExit(1)

print(f"Factura {factura.id} ({factura.numero}):")
print(f"  cabecera actual : subtotal={cab_subtotal} impuestos={cab_impuestos} total={cab_total}")
print(f"  cabecera nueva  : subtotal={nuevo_subtotal} impuestos={nuevo_iva} total={nuevo_total}")
print(
    f"  item a crear    : {linea['descripcion']!r} cant={linea['cantidad']} vu={linea['valor_unitario']}"
)

if APLICAR:
    with transaction.atomic():
        Factura.objects.filter(pk=factura.pk).update(
            subtotal=nuevo_subtotal, impuestos=nuevo_iva, total=nuevo_total
        )
        ItemFactura.objects.create(
            factura=factura,
            linea_id=linea.get("linea_id", ""),
            codigo=linea.get("codigo", ""),
            descripcion=linea.get("descripcion", ""),
            cantidad=linea.get("cantidad", 1),
            unidad_medida=linea.get("unidad_medida", "UND"),
            valor_unitario=linea.get("valor_unitario", 0),
            porcentaje_iva=linea.get("porcentaje_iva", 0),
            valor_iva=linea.get("valor_iva"),
            codigo_exencion_iva=linea.get("codigo_exencion_iva", ""),
            subtotal=linea.get("subtotal", 0),
            total=linea.get("total", 0),
            orden=1,
        )
    print("APLICADO.")
else:
    print("SIMULACION -- nada escrito (pasar --aplicar para escribir).")
