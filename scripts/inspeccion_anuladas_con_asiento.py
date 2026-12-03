"""Solo lectura: asientos ligados a facturas ANULADAS (factura, nota o pagos/cobros)."""

from apps.clientes.models import PagoCliente
from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura, NotaCredito
from apps.proveedores.models import PagoProveedor

an = {f.id: f for f in Factura.objects.filter(estado="ANULADA")}
print("facturas ANULADA:", len(an), [f.numero for f in an.values()])
for a in AsientoContable.objects.filter(
    documento_origen_app="facturas",
    documento_origen_modelo="Factura",
    documento_origen_id__in=list(an),
):
    f = an[a.documento_origen_id]
    print(
        "FACTURA",
        f.numero,
        f.naturaleza,
        a.numero,
        a.estado,
        a.fecha,
        a.debe_total,
        "reversado" if a.documento_origen_reversado else "",
        a.periodo_contable.estado if a.periodo_contable_id else "",
    )
for n in NotaCredito.objects.filter(factura_id__in=list(an)):
    for a in AsientoContable.objects.filter(
        documento_origen_modelo="NotaCredito", documento_origen_id=n.id
    ):
        print("NOTA", n.numero, "->", n.factura.numero, a.numero, a.estado, a.fecha, a.debe_total)
uu = {f.uuid: f for f in an.values()}
for p in PagoProveedor.objects.filter(cuenta_pagar__factura_uuid__in=list(uu)):
    for a in AsientoContable.objects.filter(
        documento_origen_modelo="PagoProveedor", documento_origen_id=p.id
    ):
        print(
            "PAGOPROV",
            uu[p.cuenta_pagar.factura_uuid].numero,
            a.numero,
            a.estado,
            a.fecha,
            a.debe_total,
            "reversado" if a.documento_origen_reversado else "",
        )
for p in PagoCliente.objects.filter(cartera__factura_uuid__in=list(uu)):
    for a in AsientoContable.objects.filter(
        documento_origen_modelo="PagoCliente", documento_origen_id=p.id
    ):
        print(
            "COBRO",
            uu[p.cartera.factura_uuid].numero,
            a.numero,
            a.estado,
            a.fecha,
            a.debe_total,
            "reversado" if a.documento_origen_reversado else "",
        )
