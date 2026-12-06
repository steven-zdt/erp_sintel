"""
Management command to seed accounting configuration (ReglaContable and TarifaImpuesto)

Usage:
    python manage.py seed_reglas_contables
    python manage.py seed_reglas_contables --dry-run

v3.0: Fase 0 (Preparación) — Initializes centralized accounting configuration
"""

from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand

from apps.contabilidad.models import ReglaContable, TarifaImpuesto, TipoComprobante
from apps.gastos.choices.categoria_contable import CATEGORIA_CONTABLE_CHOICES

# ============================================================================
# COMPROBANTES CONTABLES (Plantillas de documentos)
# ============================================================================

COMPROBANTES_DEFECTO = [
    {"codigo": "CC", "nombre": "Comprobante de Contabilidad", "prefijo": "CC"},
    {"codigo": "RC", "nombre": "Recibo de Caja", "prefijo": "RC"},
    {"codigo": "CE", "nombre": "Comprobante de Egreso", "prefijo": "CE"},
    {"codigo": "FV", "nombre": "Factura de Venta", "prefijo": "FV"},
    {"codigo": "DS", "nombre": "Documento Soporte", "prefijo": "DS"},
    {"codigo": "NC", "nombre": "Nota Crédito", "prefijo": "NC"},
    {"codigo": "ND", "nombre": "Nota Débito", "prefijo": "ND"},
    {"codigo": "GN", "nombre": "Gasto de Nómina", "prefijo": "GN"},
]

# ============================================================================
# REGLAS CONTABLES (Transaction Type + Economic Concept → PUC Account)
# ============================================================================

REGLAS_DEFECTO = [
    # AJUSTE AL PESO (ExtractorFacturas._ajustar_redondeo)
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "AJUSTE_REDONDEO_GASTO",
        "cuenta_codigo": "519595",
        "descripcion": "Ajuste al peso (gasto) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "AJUSTE_REDONDEO_INGRESO",
        "cuenta_codigo": "429505",
        "descripcion": "Ajuste al peso (ingreso) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "AJUSTE_REDONDEO_GASTO",
        "cuenta_codigo": "519595",
        "descripcion": "Ajuste al peso (gasto) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "AJUSTE_REDONDEO_INGRESO",
        "cuenta_codigo": "429505",
        "descripcion": "Ajuste al peso (ingreso) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "AJUSTE_REDONDEO_GASTO",
        "cuenta_codigo": "519595",
        "descripcion": "Ajuste al peso (gasto) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "AJUSTE_REDONDEO_INGRESO",
        "cuenta_codigo": "429505",
        "descripcion": "Ajuste al peso (ingreso) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "AJUSTE_REDONDEO_GASTO",
        "cuenta_codigo": "519595",
        "descripcion": "Ajuste al peso (gasto) por redondeo del documento electronico",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "AJUSTE_REDONDEO_INGRESO",
        "cuenta_codigo": "429505",
        "descripcion": "Ajuste al peso (ingreso) por redondeo del documento electronico",
    },
    # VENTAS (VENTA_FACTURA)
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "INGRESO_PRINCIPAL",
        "cuenta_codigo": "413501",
        "descripcion": "Ingresos por venta de productos/servicios",
    },
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "IVA_GENERADO",
        "cuenta_codigo": "240801",
        "descripcion": "IVA generado en venta (19%)",
    },
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "RETEFUENTE",
        # Retenciones que nos practica el cliente: activo 1355. El CRM las
        # sembraba en 2355xx, que en el PUC semilla es "Deudas con socios".
        "cuenta_codigo": "135515",
        "descripcion": "Anticipos de retención en la fuente (retención cliente)",
    },
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "RETEICA",
        "cuenta_codigo": "135518",
        "descripcion": "Anticipos de ReteICA (retención cliente)",
    },
    {
        "tipo_transaccion": "VENTA_FACTURA",
        "concepto": "RETEIVA",
        "cuenta_codigo": "135517",
        "descripcion": "Anticipos de ReteIVA (retención cliente)",
    },
    {
        "tipo_transaccion": "VENTA_FACTURA",
        # Concepto que emite ExtractorFacturas. En el CRM se sembraba "CXC" (sin
        # consumidor) y ninguna factura de venta llegaba al libro por el pull.
        "concepto": "CXC_CLIENTES",
        "cuenta_codigo": "130505",
        "descripcion": "Clientes — Cuentas por Cobrar",
    },
    # NOTA CRÉDITO (VENTA_NOTA_CREDITO) -- reversa de VENTA_FACTURA con los
    # conceptos que emite ExtractorFacturas (el CRM sembraba "DEVOLUCIONES",
    # sin consumidor: ninguna nota credito de venta llegaba al libro).
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "DEVOLUCION_VENTA",
        "cuenta_codigo": "417505",
        "descripcion": "Devoluciones en ventas",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "IVA_GENERADO",
        "cuenta_codigo": "240801",
        "descripcion": "Reversion IVA generado por devolucion en venta",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "RETEFUENTE",
        "cuenta_codigo": "135515",
        "descripcion": "Reversion retencion en la fuente (retención cliente)",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "RETEICA",
        "cuenta_codigo": "135518",
        "descripcion": "Reversion ReteICA (retención cliente)",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "RETEIVA",
        "cuenta_codigo": "135517",
        "descripcion": "Reversion ReteIVA (retención cliente)",
    },
    {
        "tipo_transaccion": "VENTA_NOTA_CREDITO",
        "concepto": "CXC_CLIENTES",
        "cuenta_codigo": "130505",
        "descripcion": "Clientes — disminucion de la cuenta por cobrar",
    },
    # COMPRAS (COMPRA_GASTO). La linea de gasto usa Gasto.categoria_contable
    # como concepto (reglas al final, CUENTA_POR_CATEGORIA_GASTO); GASTO_GENERAL
    # cubre gastos sin categoria y facturas de COMPRA.
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "GASTO_GENERAL",
        "cuenta_codigo": "519595",
        "descripcion": "Otros gastos diversos (General)",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "IVA_DESCONTABLE",
        "cuenta_codigo": "240802",
        "descripcion": "IVA descontable en compras",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "RETEFUENTE",
        "cuenta_codigo": "236540",
        "descripcion": "Retención en la fuente por pagar (retenemos a proveedor)",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "RETEICA",
        "cuenta_codigo": "236805",
        "descripcion": "Retención ICA por pagar",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "RETEIVA",
        "cuenta_codigo": "236799",
        "descripcion": "Retención IVA por pagar",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "PASIVO_COMPRA_GASTO",
        "cuenta_codigo": "233595",
        "descripcion": "Costos y gastos por pagar — Proveedores nacionales",
    },
    # COMPRA INVENTARIO
    {
        "tipo_transaccion": "COMPRA_INVENTARIO",
        "concepto": "INVENTARIO_PRODUCTO",
        "cuenta_codigo": "143505",
        "descripcion": "Inventario de mercancías",
    },
    {
        "tipo_transaccion": "COMPRA_INVENTARIO",
        "concepto": "PASIVO_COMPRA_INVENTARIO",
        "cuenta_codigo": "220505",
        "descripcion": "Proveedores nacionales (Inventario)",
    },
    # INVENTARIO (SALIDA_INVENTARIO_VENTA)
    {
        "tipo_transaccion": "SALIDA_INVENTARIO_VENTA",
        "concepto": "COSTO_VENTA_PRODUCTO",
        "cuenta_codigo": "613501",
        "descripcion": "Costo de ventas y prestación de servicios",
    },
    {
        "tipo_transaccion": "SALIDA_INVENTARIO_VENTA",
        "concepto": "INVENTARIO_PRODUCTO",
        "cuenta_codigo": "143505",
        "descripcion": "Mercancías no fabricadas — Inventario",
    },
    # BAJA INVENTARIO
    {
        "tipo_transaccion": "BAJA_INVENTARIO",
        "concepto": "GASTO_DETERIORO_INVENTARIO",
        "cuenta_codigo": "529901",
        "descripcion": "Gasto por deterioro/pérdida de inventarios",
    },
    {
        "tipo_transaccion": "BAJA_INVENTARIO",
        "concepto": "GASTO_CONSUMO_INTERNO",
        "cuenta_codigo": "519595",
        "descripcion": "Gasto por consumo interno de inventarios",
    },
    {
        "tipo_transaccion": "BAJA_INVENTARIO",
        "concepto": "INVENTARIO_PRODUCTO",
        "cuenta_codigo": "143505",
        "descripcion": "Salida de inventario por baja/consumo",
    },
    # AJUSTE INVENTARIO
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "INVENTARIO_PRODUCTO",
        "cuenta_codigo": "143505",
        "descripcion": "Entrada/Salida de inventario por ajuste",
    },
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "INGRESO_AJUSTE_INVENTARIO",
        "cuenta_codigo": "425050",
        "descripcion": "Ingresos por ajustes de inventario (Sobrantes)",
    },
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "COSTO_VENTA_DEVOLUCION",
        "cuenta_codigo": "613501",
        "descripcion": "Ajuste al costo por devolución",
    },
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "AJUSTE_CONTABLE",
        "cuenta_codigo": "519595",
        "descripcion": "Ajuste contable genérico",
    },
    # NOTA CREDITO COMPRA (COMPRA_NOTA_CREDITO)
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        # Concepto que emite ExtractorFacturas (el CRM sembraba
        # "DEVOLUCIONES_COMPRA" contra la misma CxP que PASIVO_COMPRA_GASTO).
        "concepto": "DEVOLUCION_COMPRA",
        # G6-05: la compra de una factura va al gasto 519595 (GASTO_GENERAL); su devolucion
        # reversa ese mismo gasto, no la clase 6 (daba un costo negativo y utilidad bruta > ingresos).
        "cuenta_codigo": "519595",
        "descripcion": "Devoluciones y descuentos en compras (reversa el gasto de la compra)",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "IVA_DESCONTABLE",
        "cuenta_codigo": "240802",
        "descripcion": "Ajuste IVA descontable por devolucion en compra",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "RETEFUENTE",
        "cuenta_codigo": "236540",
        "descripcion": "Ajuste retencion fuente por devolucion en compra",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "RETEICA",
        "cuenta_codigo": "236805",
        "descripcion": "Ajuste ReteICA por devolucion en compra",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "RETEIVA",
        "cuenta_codigo": "236799",
        "descripcion": "Ajuste ReteIVA por devolucion en compra",
    },
    {
        "tipo_transaccion": "COMPRA_NOTA_CREDITO",
        "concepto": "PASIVO_COMPRA_GASTO",
        "cuenta_codigo": "233595",
        "descripcion": "Ajuste CxP proveedor por devolucion en compra",
    },
    # NÓMINA (NOMINA_LIQUIDACION)
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "SUELDO",
        "cuenta_codigo": "510506",
        "descripcion": "Gastos de personal — Sueldos",
    },
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "AUXILIO_TRANSPORTE",
        "cuenta_codigo": "510527",
        "descripcion": "Auxilio de transporte",
    },
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "OTROS_DEVENGOS",
        "cuenta_codigo": "510595",
        "descripcion": "Otros devengos del empleado",
    },
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "SALUD_EMPLEADO",
        "cuenta_codigo": "237005",
        "descripcion": "Salud empleado (aporte empleado 4%)",
    },
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "PENSION_EMPLEADO",
        # 237010 "Aportes a Fondos de Pensiones AFP", no 237006 "Aportes a Riesgos Laborales ARL": el descuento de
        # pension del empleado no es ARL (la ARL la paga 100% el empleador y en la planilla PILA va aparte).
        "cuenta_codigo": "237010",
        "descripcion": "Pension empleado (aporte empleado 4%)",
    },
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "PRESTAMOS_EMPLEADO",
        "cuenta_codigo": "259595",
        "descripcion": "Prestamos y descuentos varios al empleado",
    },
    {
        "tipo_transaccion": "NOMINA_LIQUIDACION",
        "concepto": "SALARIO_POR_PAGAR",
        "cuenta_codigo": "250505",
        "descripcion": "Salarios por pagar",
    },
    # PROVISIONES NÓMINA (NOMINA_PROVISION)
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "APORTE_PATRONAL",
        "cuenta_codigo": "510568",
        "descripcion": "Aportes patronales (salud + pensión + ARL + parafiscales)",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "SALUD_PATRONAL",
        "cuenta_codigo": "237007",
        "descripcion": "Salud patronal (8.5% IBC) — por pagar",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "PENSION_PATRONAL",
        "cuenta_codigo": "237008",
        "descripcion": "Pensión patronal (12% IBC) — por pagar",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "ARL",
        "cuenta_codigo": "237009",
        "descripcion": "ARL (seguro ocupacional) — por pagar",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "CAJA_COMPENSACION",
        # 237025 "Aportes Caja de Compensacion": 237010 es la de fondos de pensiones y la usa PENSION_EMPLEADO.
        "cuenta_codigo": "237025",
        "descripcion": "Caja de Compensación (4%) — por pagar",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "ICBF",
        "cuenta_codigo": "237011",
        "descripcion": "ICBF (3%) — por pagar",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "SENA",
        "cuenta_codigo": "237012",
        "descripcion": "SENA (2%) — por pagar",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "CESANTIAS",
        "cuenta_codigo": "251005",
        "descripcion": "Cesantías por pagar (8.33%)",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "PRIMA_SERVICIOS",
        "cuenta_codigo": "252005",
        "descripcion": "Prima de servicios por pagar (8.33%)",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "VACACIONES",
        "cuenta_codigo": "252510",
        "descripcion": "Vacaciones por pagar (4.17%)",
    },
    {
        "tipo_transaccion": "NOMINA_PROVISION",
        "concepto": "INTERESES_CESANTIAS",
        "cuenta_codigo": "252005",
        "descripcion": "Intereses sobre cesantías por pagar (1%)",
    },
    # COSTO DE VENTA (INVENTARIO_COSTO_VENTA)
    {
        "tipo_transaccion": "INVENTARIO_COSTO_VENTA",
        "concepto": "COSTO_VENTAS",
        "cuenta_codigo": "613501",
        "descripcion": "Costo de ventas (mercancías no fabricadas)",
    },
    {
        "tipo_transaccion": "INVENTARIO_COSTO_VENTA",
        "concepto": "INVENTARIO_MERCANCIAS",
        "cuenta_codigo": "143505",
        "descripcion": "Mercancías no fabricadas (salida)",
    },
    # AJUSTE INVENTARIO (AJUSTE_INVENTARIO)
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "GASTO_BAJA_INVENTARIO",
        "cuenta_codigo": "529901",
        "descripcion": "Gasto por deterioro/pérdida de inventarios",
    },
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "AJUSTE_INVENTARIO_INGRESO",
        "cuenta_codigo": "425050",
        "descripcion": "Ingresos por ajustes de inventario (Sobrantes)",
    },
    {
        "tipo_transaccion": "AJUSTE_INVENTARIO",
        "concepto": "INVENTARIO_MERCANCIAS",
        "cuenta_codigo": "143505",
        "descripcion": "Mercancías no fabricadas (ajuste)",
    },
    # PAGO NÓMINA (NOMINA_PAGO)
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_SUELDOS",
        "cuenta_codigo": "510506",
        "descripcion": "Gastos de personal — Sueldos",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_AUXILIO_TRANSPORTE",
        "cuenta_codigo": "510527",
        "descripcion": "Auxilio de transporte",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_HORAS_EXTRAS",
        "cuenta_codigo": "510515",
        "descripcion": "Horas extras y recargos",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_PRIMA_SERVICIOS",
        "cuenta_codigo": "510536",
        "descripcion": "Prima de servicios pagada con la nomina",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_CESANTIAS",
        "cuenta_codigo": "510530",
        "descripcion": "Cesantias liquidadas y pagadas con la nomina",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_INTERESES_CESANTIAS",
        "cuenta_codigo": "510533",
        "descripcion": "Intereses de cesantias liquidados y pagados con la nomina",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_VACACIONES",
        "cuenta_codigo": "510539",
        "descripcion": "Vacaciones liquidadas y pagadas con la nomina",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_OTROS_DEVENGOS",
        "cuenta_codigo": "510595",
        "descripcion": "Otros devengos del empleado",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_APORTE_SALUD",
        "cuenta_codigo": "237005",
        "descripcion": "Salud empleado (aporte empleado 4%)",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_APORTE_PENSION",
        "cuenta_codigo": "237010",  # Fondos de Pensiones AFP, no la cuenta de ARL (ver NOMINA_LIQUIDACION)
        "descripcion": "Pension empleado (aporte empleado 4%)",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_PRESTAMOS",
        "cuenta_codigo": "136595",
        "descripcion": "Recuperación de préstamos a empleados",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "NOMINA_DESCUENTOS",
        "cuenta_codigo": "237095",
        "descripcion": "Descuentos varios de nómina",
    },
    {
        "tipo_transaccion": "NOMINA_PAGO",
        "concepto": "PASIVO_NOMINA_POR_PAGAR",
        "cuenta_codigo": "250505",
        "descripcion": "Obligaciones laborales por pagar",
    },
    # PAGO A PROVEEDORES (PAGO_PROVEEDOR): cancela la CxP contra el banco (Comprobante de Egreso)
    {
        "tipo_transaccion": "PAGO_PROVEEDOR",
        "concepto": "PASIVO_COMPRA_GASTO",
        "cuenta_codigo": "233595",
        "descripcion": "Cancelacion de la cuenta por pagar al proveedor",
    },
    {
        "tipo_transaccion": "PAGO_PROVEEDOR",
        "concepto": "BANCOS_PAGO_PROVEEDOR",
        "cuenta_codigo": "111005",
        "descripcion": "Bancos moneda nacional (salida por pago a proveedor)",
    },
    {
        "tipo_transaccion": "PAGO_PROVEEDOR",
        "concepto": "DEUDA_SOCIOS",
        "cuenta_codigo": "235510",
        "descripcion": "Abono a la deuda con un socio (devolucion de su prestamo)",
    },
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": "BANCOS_PAGO_GASTO",
        "cuenta_codigo": "111005",
        "descripcion": "Gasto pagado (documento soporte)",
    },
    {
        "tipo_transaccion": "PAGO_NOMINA",
        "concepto": "PASIVO_NOMINA_POR_PAGAR",
        "cuenta_codigo": "250505",
        "descripcion": "Cancelacion de la nomina por pagar",
    },
    {
        "tipo_transaccion": "PAGO_NOMINA",
        "concepto": "BANCOS_PAGO_NOMINA",
        "cuenta_codigo": "111005",
        "descripcion": "Salida de banco por nomina",
    },
    {
        "tipo_transaccion": "PAGO_LIQUIDACION",
        "concepto": "LIQ_CESANTIAS",
        "cuenta_codigo": "510530",
        "descripcion": "Cesantias liquidadas",
    },
    {
        "tipo_transaccion": "PAGO_LIQUIDACION",
        "concepto": "LIQ_INTERESES_CESANTIAS",
        "cuenta_codigo": "510533",
        "descripcion": "Intereses de cesantias liquidados",
    },
    {
        "tipo_transaccion": "PAGO_LIQUIDACION",
        "concepto": "LIQ_PRIMA",
        "cuenta_codigo": "510536",
        "descripcion": "Prima liquidada",
    },
    {
        "tipo_transaccion": "PAGO_LIQUIDACION",
        "concepto": "LIQ_VACACIONES",
        "cuenta_codigo": "510539",
        "descripcion": "Vacaciones liquidadas",
    },
    {
        "tipo_transaccion": "PAGO_LIQUIDACION",
        "concepto": "LIQ_PRESTAMOS",
        "cuenta_codigo": "136595",
        "descripcion": "Prestamo al empleado descontado en la liquidacion",
    },
    {
        "tipo_transaccion": "PAGO_LIQUIDACION",
        "concepto": "BANCOS_PAGO_NOMINA",
        "cuenta_codigo": "111005",
        "descripcion": "Salida de banco por liquidacion",
    },
    # PRESTAMO DE UN SOCIO (PRESTAMO_RECIBIDO): entra al banco y queda la deuda con el socio
    {
        "tipo_transaccion": "PRESTAMO_RECIBIDO",
        "concepto": "BANCOS_PRESTAMO_RECIBIDO",
        "cuenta_codigo": "111005",
        "descripcion": "Bancos moneda nacional (entrada del prestamo)",
    },
    {
        "tipo_transaccion": "PRESTAMO_RECIBIDO",
        "concepto": "DEUDA_SOCIOS",
        "cuenta_codigo": "235510",
        "descripcion": "Deuda con el socio que presto a la empresa",
    },
    # COBRO A CLIENTES (RECAUDO_CLIENTE): cancela la CxC contra el banco (Recibo de Caja)
    {
        "tipo_transaccion": "RECAUDO_CLIENTE",
        "concepto": "CXC_CLIENTES",
        "cuenta_codigo": "130505",
        "descripcion": "Cancelacion de la cuenta por cobrar al cliente",
    },
    {
        "tipo_transaccion": "RECAUDO_CLIENTE",
        "concepto": "BANCOS_RECAUDO_CLIENTE",
        "cuenta_codigo": "111005",
        "descripcion": "Bancos moneda nacional (entrada por cobro a cliente)",
    },
]

# Cuenta de gasto por cada Gasto.categoria_contable (ExtractorGastos la emite
# como concepto de la linea DEBE). Todas existen en seed_cuentas_puc_pymes.
CUENTA_POR_CATEGORIA_GASTO = {
    "ARRENDAMIENTOS": "541005",
    "SERVICIOS_PUBLICOS": "571095",
    "PAPELERIA_UTILES": "599510",
    "MANTENIMIENTO_REPARACIONES": "575595",
    "EQUIPOS_HERRAMIENTAS": "599540",
    "LICENCIAS_SOFTWARE": "573505",
    "HOSTING_DOMINIO": "573510",
    "TRANSPORTE_FLETES": "572005",
    "COMBUSTIBLE": "599515",
    "VIATICOS": "599530",
    "PUBLICIDAD_MARKETING": "572505",
    "SEGUROS": "569505",
    "IMPUESTOS_TASAS": "539505",
    "HONORARIOS": "529505",
    "SERVICIOS_PROFESIONALES": "576505",
    "ASEO_CAFETERIA": "599505",
    "VIGILANCIA_SEGURIDAD": "570510",
    "CAPACITACION": "516005",
    "GASTOS_FINANCIEROS": "599545",
    "COMISIONES_BANCARIAS": "599545",
    "SUSCRIPCIONES": "599525",
    "ELEMENTOS_PROTECCION": "514005",
    "MATERIALES_INSUMOS": "599555",
    "ADECUACIONES_INSTALACIONES": "576005",
    "COMUNICACIONES": "571510",
    "ENERGIA": "571010",
    "LIMPEZA_ASEO": "570505",
    "TECNOLOGIA_INFORMATICA": "573515",
    "GASTOS_LEGALES": "589505",
    "SEGURIDAD_SOCIAL": "510568",
    "PARAFISCALES": "510570",
    "TRIBUTARIOS": "539505",
    "OTROS": "599595",
}

REGLAS_DEFECTO += [
    {
        "tipo_transaccion": "COMPRA_GASTO",
        "concepto": categoria,
        "cuenta_codigo": CUENTA_POR_CATEGORIA_GASTO[categoria],
        "descripcion": f"Gasto por categoria: {nombre}",
    }
    for categoria, nombre in CATEGORIA_CONTABLE_CHOICES
]

# Parte de un pago hecha con fondos entregados antes a una persona (contabilidad.PagoConFondos).
REGLAS_DEFECTO += [
    {
        "tipo_transaccion": tipo,
        "concepto": "FONDOS_ENTREGADOS",
        "cuenta_codigo": "133095",
        "descripcion": "Pagado con fondos entregados a una persona para pagos de la empresa",
    }
    for tipo in ("PAGO_PROVEEDOR", "PAGO_NOMINA", "PAGO_LIQUIDACION", "COMPRA_GASTO")
]

# ============================================================================
# TARIFAS IMPUESTO (Tax Rates + Exoneration Rules)
# ============================================================================

TARIFAS_DEFECTO = [
    # IVA (2026 standard rates)
    {
        "tipo": "IVA",
        "valor_porcentaje": Decimal("19.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "IVA general 19%",
    },
    {
        "tipo": "IVA",
        "valor_porcentaje": Decimal("5.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "IVA reducido 5%",
    },
    # RETEFUENTE
    {
        "tipo": "RETEFUENTE",
        "valor_porcentaje": Decimal("2.50"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Retefuente compras (2.5% si base ≥ 27 UVT)",
    },
    {
        "tipo": "RETEFUENTE",
        "valor_porcentaje": Decimal("4.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Retefuente servicios (4% declarantes)",
    },
    {
        "tipo": "RETEFUENTE",
        "valor_porcentaje": Decimal("11.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Retefuente honorarios personas naturales (11%)",
    },
    # RETEICA
    {
        "tipo": "RETEICA",
        "valor_porcentaje": Decimal("0.69"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "ReteICA (0.69% estimado — varía por actividad y municipio)",
    },
    # RETEIVA
    {
        "tipo": "RETEIVA",
        "valor_porcentaje": Decimal("15.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "ReteIVA (15% del IVA si base ≥ 4 UVT)",
    },
    # APORTES NÓMINA EMPLEADO
    {
        "tipo": "SALUD_EMPLEADO",
        "valor_porcentaje": Decimal("4.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Aporte salud empleado (4% IBC)",
    },
    {
        "tipo": "PENSION_EMPLEADO",
        "valor_porcentaje": Decimal("4.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Aporte pensión empleado (4% IBC)",
    },
    # APORTES PATRONALES
    {
        "tipo": "SALUD_PATRONAL",
        "valor_porcentaje": Decimal("8.50"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": True,
        "base_minima_uvt": Decimal("10"),
        "descripcion": "Aporte salud patronal (8.5%) — exonerado <10 SMMLV (art. 114-1 ET)",
    },
    {
        "tipo": "PENSION_PATRONAL",
        "valor_porcentaje": Decimal("12.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Aporte pensión patronal (12% IBC)",
    },
    {
        "tipo": "ARL",
        "valor_porcentaje": Decimal("0.52"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Seguro ARL (0.52% - 6.96% según nivel I-V)",
    },
    {
        "tipo": "CAJA",
        "valor_porcentaje": Decimal("4.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": True,
        "base_minima_uvt": Decimal("10"),
        "descripcion": "Caja de Compensación (4%) — exonerado <10 SMMLV (art. 114-1 ET)",
    },
    {
        "tipo": "ICBF",
        "valor_porcentaje": Decimal("3.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": True,
        "base_minima_uvt": Decimal("10"),
        "descripcion": "ICBF (3%) — exonerado <10 SMMLV (art. 114-1 ET)",
    },
    {
        "tipo": "SENA",
        "valor_porcentaje": Decimal("2.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": True,
        "base_minima_uvt": Decimal("10"),
        "descripcion": "SENA (2%) — exonerado <10 SMMLV (art. 114-1 ET)",
    },
    # PROVISIONES
    {
        "tipo": "CESANTIAS",
        "valor_porcentaje": Decimal("8.33"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Provisión cesantías (8.33% anual = 0.694% mensual)",
    },
    {
        "tipo": "INTERESES_CESANTIAS",
        "valor_porcentaje": Decimal("1.00"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Provisión intereses cesantías (1% anual)",
    },
    {
        "tipo": "PRIMA_SERVICIOS",
        "valor_porcentaje": Decimal("8.33"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Provisión prima servicios (8.33% anual = 0.694% mensual)",
    },
    {
        "tipo": "VACACIONES",
        "valor_porcentaje": Decimal("4.17"),
        "fecha_inicio": date(2020, 1, 1),
        "fecha_fin": None,
        "exonerado": False,
        "base_minima_uvt": Decimal("0"),
        "descripcion": "Provisión vacaciones (4.17% anual = 15 días/año)",
    },
]


class Command(BaseCommand):
    help = "Seed default accounting configuration (ReglaContable and TarifaImpuesto)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be seeded without actually doing it",
        )

    def handle(self, *args, **options):
        from django.db import connection

        dry_run = options.get("dry_run", False)

        self.stdout.write(self.style.SUCCESS("Seeding..."))

        # Get the Empresa (singleton)
        from django.apps import apps

        try:
            Empresa = apps.get_model("empresa", "Empresa")
            empresa = Empresa.objects.first()
            if not empresa:
                self.stdout.write(self.style.ERROR("    [ERROR] No Empresa configured"))
                return
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"    [WARNING] Could not retrieve Empresa: {e}"))
            return

        # Ensure tables exist (Basic check)
        try:
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT EXISTS(SELECT 1 FROM information_schema.tables WHERE table_name = 'contabilidad_reglacontable')"
                )
                if not cursor.fetchone()[0]:
                    self.stdout.write(
                        self.style.WARNING(
                            "    [WARNING] Accounting tables not found. Run migrate first."
                        )
                    )
                    return
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"    Warning: Could not check tables: {e}"))

        # Seed TipoComprobante v3.6
        # WARNING: BUGFIX: get_or_create() ejecutaba el INSERT real sin
        # importar --dry-run (el flag solo suprimia el mensaje de exito)
        # -- confirmado en vivo: una corrida "--dry-run" en el CRM
        # home escribio 62 ReglaContable + 19 TarifaImpuesto reales
        # (auditoria CONT-19, 2026-08-26). En dry_run solo se verifica
        # existencia (.exists()), nunca se llama get_or_create().
        comprobantes_created = 0
        for comp_dict in COMPROBANTES_DEFECTO:
            try:
                if dry_run:
                    if not TipoComprobante.objects.filter(codigo=comp_dict["codigo"]).exists():
                        comprobantes_created += 1
                    continue
                comp, created = TipoComprobante.objects.get_or_create(
                    codigo=comp_dict["codigo"],
                    defaults={
                        "nombre": comp_dict["nombre"],
                        "prefijo": comp_dict["prefijo"],
                        "consecutivo_actual": 1,
                        "activa": True,
                    },
                )
                if created:
                    comprobantes_created += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"    [OK] Created voucher type: {comp.codigo} ({comp.nombre})"
                        )
                    )
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"    Error creating voucher type: {e}"))

        # Seed ReglaContable
        reglas_created = 0
        for regla_dict in REGLAS_DEFECTO:
            try:
                if dry_run:
                    if not ReglaContable.objects.filter(
                        tipo_transaccion=regla_dict["tipo_transaccion"],
                        concepto=regla_dict["concepto"],
                    ).exists():
                        reglas_created += 1
                    continue
                regla, created = ReglaContable.objects.get_or_create(
                    tipo_transaccion=regla_dict["tipo_transaccion"],
                    concepto=regla_dict["concepto"],
                    defaults={
                        "cuenta_codigo": regla_dict["cuenta_codigo"],
                        "descripcion": regla_dict["descripcion"],
                        "activo": True,
                    },
                )
                if created:
                    reglas_created += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"    [OK] Created rule: {regla.tipo_transaccion} + {regla.concepto} → {regla.cuenta_codigo}"
                        )
                    )
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"    Error creating rule: {e}"))

        # Seed TarifaImpuesto
        tarifas_created = 0
        for tarifa_dict in TARIFAS_DEFECTO:
            try:
                if dry_run:
                    if not TarifaImpuesto.objects.filter(
                        tipo=tarifa_dict["tipo"],
                        valor_porcentaje=tarifa_dict["valor_porcentaje"],
                        fecha_inicio=tarifa_dict["fecha_inicio"],
                    ).exists():
                        tarifas_created += 1
                    continue
                tarifa, created = TarifaImpuesto.objects.get_or_create(
                    tipo=tarifa_dict["tipo"],
                    valor_porcentaje=tarifa_dict["valor_porcentaje"],
                    fecha_inicio=tarifa_dict["fecha_inicio"],
                    defaults={
                        "fecha_fin": tarifa_dict["fecha_fin"],
                        "vigente": True,
                        "exonerado": tarifa_dict["exonerado"],
                        "base_minima_uvt": tarifa_dict["base_minima_uvt"],
                    },
                )
                if created:
                    tarifas_created += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"    [OK] Created rate: {tarifa.tipo} {tarifa.valor_porcentaje}%"
                        )
                    )
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"    Error creating rate: {e}"))

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"    [DRY-RUN] Would create {reglas_created} rules + {tarifas_created} rates"
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"    [SUCCESS] Created {reglas_created} rules + {tarifas_created} rates"
                )
            )

        self.stdout.write(self.style.SUCCESS("\n[SUCCESS] Seeding complete!"))
