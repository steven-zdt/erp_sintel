"""Solo lectura: CxP/Cartera de facturas ANULADA (y filas NC) con todo lo que las referencia."""

from apps.bancos.models import MovimientoBancarioAplicacion
from apps.clientes.models import Cartera, PagoCliente
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, PagoProveedor

fs = list(Factura.objects.filter(estado="ANULADA")) + list(Factura.objects.filter(tipo="NC"))
vistos = set()
for f in fs:
    if f.id in vistos:
        continue
    vistos.add(f.id)
    cxps = list(CuentasPagar.objects.filter(factura_uuid=f.uuid))
    cars = list(Cartera.objects.filter(factura_uuid=f.uuid))
    if not cxps and not cars:
        print(f"{f.numero} {f.tipo} {f.estado} {f.naturaleza}: sin CxP ni Cartera")
    for c in cxps:
        pagos = list(PagoProveedor.objects.filter(cuenta_pagar=c))
        apl = MovimientoBancarioAplicacion.objects.filter(referencia_uuid=c.uuid)
        print(
            f"{f.numero} {f.tipo} {f.estado}: CxP id={c.id} valor={c.valor_total} pagado={c.valor_pagado} {c.estado_pago} tipo_deuda={c.tipo_deuda} pagos={[(p.id, p.monto, str(p.fecha), p.origen, p.contabilizar) for p in pagos]} aplicaciones_banco={[(a.id, a.transaccion_id, a.valor if hasattr(a, 'valor') else '') for a in apl]}"
        )
    for c in cars:
        pagos = list(PagoCliente.objects.filter(cartera=c))
        apl = MovimientoBancarioAplicacion.objects.filter(referencia_uuid=c.uuid)
        print(
            f"{f.numero} {f.tipo} {f.estado}: CARTERA id={c.id} pagado={c.valor_pagado} cobros={len(pagos)} aplicaciones_banco={apl.count()}"
        )
