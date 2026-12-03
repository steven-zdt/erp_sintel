"""Solo lectura: asientos de los pagos LOTE de las 5 notas credito de compra."""

from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura
from apps.proveedores.models import PagoProveedor

for f in Factura.objects.filter(
    tipo="NC", numero__in=["NC21076", "C107592966", "C107591967", "NC14914", "NC20465"]
):
    ids = list(
        PagoProveedor.objects.filter(cuenta_pagar__factura_uuid=f.uuid).values_list("id", flat=True)
    )
    A = AsientoContable.objects.filter(
        documento_origen_modelo="PagoProveedor", documento_origen_id__in=ids
    )
    print(
        f.numero,
        "pagos",
        ids,
        [
            (
                a.numero,
                a.estado,
                str(a.fecha),
                a.debe_total,
                "REV" if a.documento_origen_reversado else "",
                a.periodo_contable.periodo,
                a.periodo_contable.estado,
            )
            for a in A
        ],
    )
