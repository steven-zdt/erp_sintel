"""Solo lectura: muestra lo que dice el XML de una factura sobre el IVA AIU. Uso: djrun.py x.py NUMERO"""

import re
import sys

from apps.facturas.models import Factura
from apps.facturas.services.aiu import evidencia_xml

numero = sys.argv[1]
f = Factura.objects.get(numero=numero)
print("numero", f.numero, "fecha", f.fecha_emision, "naturaleza", f.naturaleza, "estado", f.estado)
print("receptor", f.receptor_nit, f.receptor_razon_social)
print("subtotal", f.subtotal, "impuestos", f.impuestos, "total", f.total)
print("modalidad", f.modalidad_iva, "base", f.aiu_base_gravable)
print("detalle", f.modalidad_iva_detalle)
xml = getattr(getattr(f, "anexos", None), "ubl_xml", None)
print("xml?", bool(xml))
if xml:
    print("evidencia", evidencia_xml(xml))
    texto = xml if isinstance(xml, str) else xml.decode("utf-8", "ignore")
    for n in re.findall(r"<cbc:Note[^>]*>(.*?)</cbc:Note>", texto, re.S):
        if len(n) < 2000:
            print("NOTA:", n.strip()[:1500])
    for tag in (
        "LineExtensionAmount",
        "TaxableAmount",
        "TaxAmount",
        "Percent",
        "Description",
        "PriceAmount",
        "InvoicedQuantity",
        "Amount",
        "AllowanceChargeReason",
    ):
        vals = re.findall(rf"<cbc:{tag}[^>]*>(.*?)</cbc:{tag}>", texto, re.S)
        if vals:
            print(tag, [v.strip()[:120] for v in vals[:40]])

from django.apps import apps as django_apps  # noqa: E402

Venta = django_apps.get_model("ventas", "Venta")
for v in Venta.objects.filter(factura_asociada=f):
    print(
        "VENTA",
        v.uuid,
        v.estado,
        "aplica_aiu",
        v.aplica_aiu,
        {
            k: getattr(v, k, None)
            for k in (
                "subtotal",
                "iva",
                "total",
                "porcentaje_aiu_admin",
                "porcentaje_aiu_imprevistos",
                "porcentaje_aiu_utilidad",
                "cotizacion_id",
            )
        },
        "cotizacion",
        getattr(v, "cotizacion_id", None),
    )
Cot = django_apps.get_model("cotizaciones", "Cotizacion")
for c in Cot.objects.filter(tercero_documento__contains=f.receptor_nit[:9]) | Cot.objects.filter(
    numero_cotizacion__regex=r"0*5[01]$"
):
    print(
        "COTIZACION",
        c.numero_cotizacion,
        c.estado,
        c.tercero_nombre,
        c.fecha_emision,
        "aiu",
        c.aplica_aiu,
        c.porcentaje_aiu_admin,
        c.porcentaje_aiu_imprevistos,
        c.porcentaje_aiu_utilidad,
        "total",
        c.total_con_impuestos,
        "iva%",
        c.iva_porcentaje,
    )
Cartera = django_apps.get_model("clientes", "Cartera")
print(
    "cartera",
    list(
        Cartera.objects.filter(numero_factura=f.numero).values(
            "valor_total", "valor_retenciones", "valor_pagado", "saldo"
        )
    ),
)
Ret = django_apps.get_model("contabilidad", "Retencion")
print(
    "retenciones",
    list(
        Ret.objects.filter(
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=f.id,
            reversada=False,
        ).values("tipo", "base", "monto")
    ),
)
