"""Solo lectura: facturas cuyo total persistido difiere del total del XML guardado (hallazgo H9 del PLAN_ACCION_PARSEO).
Escribe reportes/facturas_total_distinto_del_xml.csv.  Uso: python scripts/djrun.py --revertir --settings=config.settings.prod scripts/reporte_totales_duplicados_facturas.py"""

import csv
from decimal import Decimal

from django.db.models import Sum

from apps.contabilidad.models import AsientoContable, PeriodoContable
from apps.facturas.models import FacturaAnexos
from apps.proveedores.models import CuentasPagar
from services.document_parser.xml_parser.parser import parse_to_dto

filas = []
for an in (
    FacturaAnexos.objects.exclude(ubl_xml="").select_related("factura").order_by("factura_id")
):
    f = an.factura
    d = parse_to_dto(an.ubl_xml.encode(), "x.xml")
    t = d.get("totales") or {}
    tx = Decimal(str(t.get("total") or 0))
    if abs(tx - f.total) <= Decimal("0.01"):
        continue
    a = AsientoContable.objects.filter(
        documento_origen_app="facturas", documento_origen_modelo="Factura", documento_origen_id=f.id
    ).first()
    debe = a.movimientos.aggregate(x=Sum("debe"))["x"] if a else None
    per = (
        PeriodoContable.objects.filter(fecha_inicio__lte=a.fecha, fecha_fin__gte=a.fecha).first()
        if a
        else None
    )
    cxp = CuentasPagar.objects.filter(factura_uuid=f.uuid).first()
    filas.append(
        [
            f.uuid,
            f.numero,
            f.naturaleza,
            f.estado,
            f.emisor_razon_social,
            f.fecha_emision.date(),
            f.total,
            tx,
            f.total - tx,
            a.numero if a else "",
            a.estado if a else "",
            a.fecha if a else "",
            per.periodo if per else "",
            per.estado if per else "",
            debe if debe is not None else "",
            cxp.valor_total if cxp else "",
        ]
    )
ruta = "reportes/facturas_total_distinto_del_xml.csv"
with open(ruta, "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(
        [
            "uuid",
            "numero",
            "naturaleza",
            "estado",
            "emisor",
            "fecha_emision",
            "total_factura",
            "total_xml",
            "exceso",
            "asiento",
            "estado_asiento",
            "fecha_asiento",
            "periodo",
            "estado_periodo",
            "debe_asiento",
            "cxp_valor",
        ]
    )
    w.writerows(filas)
print(
    "filas:",
    len(filas),
    "exceso total:",
    sum(r[8] for r in filas),
    "| con asiento:",
    sum(1 for r in filas if r[9]),
)
print(ruta)
