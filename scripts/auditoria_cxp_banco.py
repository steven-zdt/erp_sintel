"""Solo lectura: respaldo bancario posible de los pagos LOTE de CxP (solo conteos; no se asume ningun cruce)."""

from collections import Counter, defaultdict

from django.db.models import Sum

from apps.bancos.models import MovimientoBancarioAplicacion, TransaccionBancaria
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, PagoProveedor

deb = TransaccionBancaria.objects.filter(valor__lt=0)
print(
    "Extractos: debitos",
    deb.count(),
    "suma",
    deb.aggregate(s=Sum("valor"))["s"],
    "| conciliados",
    deb.filter(conciliado=True).count(),
    "| con aplicacion",
    MovimientoBancarioAplicacion.objects.filter(transaccion__in=deb).count(),
)
print(
    "rango de fechas debitos:",
    deb.order_by("fecha").first().fecha if deb.exists() else None,
    "->",
    deb.order_by("-fecha").first().fecha if deb.exists() else None,
)
lote = PagoProveedor.objects.filter(origen="LOTE")
print(
    "Pagos LOTE",
    lote.count(),
    "monto",
    lote.aggregate(s=Sum("monto"))["s"],
    "| fechas",
    lote.order_by("fecha").first().fecha,
    "->",
    lote.order_by("-fecha").first().fecha,
)
por_monto = defaultdict(list)
for t in deb:
    por_monto[abs(t.valor)].append(t)
exacto = unico = 0
for p in lote:
    c = por_monto.get(p.monto, [])
    mismo_dia = [t for t in c if t.fecha == p.fecha]
    if mismo_dia:
        exacto += 1
    if len(mismo_dia) == 1:
        unico += 1
print(
    "LOTE con un debito de igual monto y MISMA fecha:",
    exacto,
    "| con exactamente un candidato:",
    unico,
)
print("LOTE por mes:", dict(sorted(Counter(p.fecha.strftime("%Y-%m") for p in lote).items())))
anio = Counter(
    f.fecha_emision.year
    for f in Factura.objects.filter(naturaleza="COMPRA", estado="ACEPTADA").exclude(tipo="NC")
    if f.uuid not in set(CuentasPagar.objects.values_list("factura_uuid", flat=True))
)
print("Compras ACEPTADA sin CxP por año:", dict(anio))
