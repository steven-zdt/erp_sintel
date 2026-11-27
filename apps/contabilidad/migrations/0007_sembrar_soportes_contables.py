"""Siembra los soportes pendientes del plan de correccion de estados financieros (SOP-01..SOP-16)."""

from decimal import Decimal

from django.db import migrations

SOPORTES = [
    (
        "SOP-01",
        "Deuda con la DIAN al 31-dic-2025",
        "Pasivos DIAN omitidos de la apertura (D 370505 / C 219510 y 240405), pagados en 2026.",
        "3984000.00",
        "Estado de cuenta DIAN al 31-dic-2025: acuerdo de pago (1.789.000) y declaracion de renta 2025 (2.195.000), recibos 490.",
    ),
    (
        "SOP-02",
        "Notas credito de compras sin factura pendiente",
        "Saldo a favor con proveedores (D 133005 / C 233595).",
        "1704791.06",
        "Relacion de las 9 notas credito de compra y confirmacion de cada proveedor (devolucion de dinero o aplicacion a futuras compras).",
    ),
    (
        "SOP-03",
        "Cartera de apertura por tercero",
        "Cobros de cartera 2025 de Vigilancia, Fortox y T&T aplicados contra la cartera de apertura sin tercero.",
        "43823630.38",
        "Relacion de cartera al 31-dic-2025 por tercero y factura; facturas FV334, FV335, FV338, FST343, FST344, FST351 y FST353.",
    ),
    (
        "SOP-04",
        "Acta de aprobacion de estados 2025 y destinacion de utilidades",
        "Traslado de la utilidad 2025 a utilidades acumuladas (D 360505 / C 370505).",
        "50165308.74",
        "Acta de asamblea que aprueba los estados 2025 y la destinacion de utilidades.",
    ),
    (
        "SOP-05",
        "Registro de activos fijos y depreciacion",
        "Depreciacion de muebles y enseres enero-octubre 2026, 10 anos linea recta (10 asientos mensuales).",
        "2551493.30",
        "Registro individual de activos con fecha de adquisicion, vida util y valor residual; depreciacion acumulada de anos anteriores.",
    ),
    (
        "SOP-06",
        "Compras de nov-dic 2025 pagadas en 2026",
        "Pasivo de apertura de proveedores (D 370505 / C 220505) y sus pagos asignados por antiguedad a las transferencias del extracto.",
        "33051735.03",
        "Relacion de proveedores y pendientes al 31-dic-2025 y las facturas que cada transferencia pago.",
    ),
    (
        "SOP-07",
        "Aporte de activos del socio",
        "Activos entregados por el socio (cuenta 329505), registrados en noviembre de 2026.",
        "62195284.00",
        "Acta o contrato de aporte, titulos de propiedad (vehiculo y motocicleta), valoracion y fecha de puesta en servicio; definir aporte en especie o revaluacion.",
    ),
    (
        "SOP-08",
        "Conteo fisico de inventario",
        "Inventario sin movimiento en 2026 (143505).",
        "16026000.00",
        "Acta de conteo fisico valorizado al corte.",
    ),
    (
        "SOP-09",
        "Declaraciones y pagos de impuestos 2026",
        "Impuesto SIMPLE bimestres 1 a 5 (D 530505 / C 240405) con el anticipo que calcula el ERP; sin intereses de mora ni sanciones.",
        "1737000.00",
        "Formularios 2593 presentados (o fecha real de presentacion), recibos de pago y declaraciones de IVA y renta 2025.",
    ),
    (
        "SOP-10",
        "Planillas PILA enero a octubre 2026",
        "PILA pagada por PSE y no registrada (diferencia contra el extracto; no se registro como gasto por decision del usuario).",
        "6267300.00",
        "Planillas PILA con el detalle de cotizantes.",
    ),
    (
        "SOP-11",
        "Soportes de gastos creados desde el extracto",
        "26 gastos creados desde el extracto sin factura.",
        "5938544.00",
        "Facturas o documentos soporte de los comercios y retiros.",
    ),
    (
        "SOP-12",
        "FV316 y NC138",
        "FV316 anulada por NC138 (no se contabiliza); la cartera de apertura podria incluir FV316.",
        "12685395.24",
        "Confirmar si FV316 estaba en la apertura de cartera; CUFE y XML de FV316 y NC138.",
    ),
    (
        "SOP-13",
        "Bonificaciones de empleados",
        "Otros devengos (bonificaciones) de empleados.",
        "6643333.00",
        "Pacto o politica que indique si son salariales o no salariales.",
    ),
    (
        "SOP-14",
        "RUT y certificado de Camara de Comercio",
        "Datos de la sociedad (razon social, capital, representante legal).",
        None,
        "RUT y certificado de Camara de Comercio vigentes.",
    ),
    (
        "SOP-15",
        "Estados financieros 2025 firmados",
        "Comparativo 2025.",
        None,
        "Estados financieros 2025 firmados, notas y certificacion.",
    ),
    (
        "SOP-16",
        "Extractos de noviembre y diciembre",
        "Conciliacion bancaria al 31-dic-2026; los pagos fechados en noviembre quedaron asociados a movimientos de octubre.",
        None,
        "Extractos bancarios de noviembre y diciembre de 2026.",
    ),
]


def sembrar(apps, schema_editor):
    SoporteContable = apps.get_model("contabilidad", "SoporteContable")
    for orden, (codigo, titulo, ajuste, valor, requerido) in enumerate(SOPORTES, start=1):
        SoporteContable.objects.get_or_create(
            codigo=codigo,
            defaults={
                "titulo": titulo,
                "ajuste": ajuste,
                "valor": Decimal(valor) if valor else None,
                "requerido": requerido,
                "orden": orden,
            },
        )


class Migration(migrations.Migration):
    dependencies = [("contabilidad", "0006_soportes_contables")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
