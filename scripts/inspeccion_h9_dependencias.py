"""Solo lectura: que cuelga de cada factura del caso H9 (asientos por origen, CxP, pagos, retenciones, NC)."""

import csv

from apps.contabilidad.models import AsientoContable, PeriodoContable, Retencion
from apps.facturas.models import Factura, NotaCredito
from apps.proveedores.models import CuentasPagar, PagoProveedor

uuids = [
    r["uuid"]
    for r in csv.DictReader(
        open("reportes/facturas_total_distinto_del_xml.csv", encoding="utf-8-sig")
    )
]
for f in Factura.objects.filter(uuid__in=uuids).order_by("fecha_emision", "numero"):
    A = AsientoContable.objects.filter(
        documento_origen_app="facturas", documento_origen_modelo="Factura", documento_origen_id=f.id
    )
    nc = NotaCredito.objects.filter(factura=f).first()
    cxp = CuentasPagar.objects.filter(factura_uuid=f.uuid).first()
    pagos = list(PagoProveedor.objects.filter(cuenta_pagar=cxp)) if cxp else []
    pas = AsientoContable.objects.filter(
        documento_origen_app="proveedores",
        documento_origen_modelo="PagoProveedor",
        documento_origen_id__in=[p.id for p in pagos],
    )
    ncas = (
        AsientoContable.objects.filter(
            documento_origen_modelo="NotaCredito", documento_origen_id=nc.id
        )
        if nc
        else []
    )
    rets = Retencion.objects.filter(
        documento_origen_app="facturas", documento_origen_modelo="Factura", documento_origen_id=f.id
    )
    print(
        f"{f.numero:>8} {f.estado:8} ps={f.estado_pago} vp={f.valor_pagado} | asientos={[(a.numero, a.estado, str(a.fecha), a.periodo_contable_id) for a in A]} | NC={'si' if nc else 'no'} ncas={[(a.numero, a.estado) for a in ncas]} | cxp={(cxp.valor_total, cxp.estado_pago, cxp.valor_pagado) if cxp else None} pagos={[(p.monto, str(p.fecha)) for p in pagos]} pasientos={[(a.numero, a.estado) for a in pas]} | rets={[(r.tipo_retencion if hasattr(r, 'tipo_retencion') else '', r.monto if hasattr(r, 'monto') else '', getattr(r, 'reversada', None)) for r in rets]}"
    )
print(
    "periodos:",
    list(
        PeriodoContable.objects.filter(fecha_inicio__year=2026)
        .order_by("fecha_inicio")
        .values_list("periodo", "estado")
    ),
)
