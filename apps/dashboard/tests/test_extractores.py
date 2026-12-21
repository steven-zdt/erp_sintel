"""
Extractores del Dashboard (Pull Model sobre los selectors de cada app).

Reescritos para el ERP single-tenant: los del CRM usaban TenantTestCase y
`extraer_metricas(empresa_id)`. Cada extractor traga sus excepciones y
devuelve ceros, asi que estos tests usan datos reales para que un nombre de
campo/selector roto no pase como "0 registros".
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.dashboard.services.extractores import (
    ClientesExtractor,
    EmpleadosExtractor,
    FacturasExtractor,
    GastosExtractor,
    InventarioExtractor,
    ProveedoresExtractor,
    ProyectosExtractor,
    SedesExtractor,
)


def _factura(
    n,
    *,
    naturaleza="VENTA",
    estado="ACEPTADA",
    estado_pago="NO_PAGADA",
    total="119000",
    emision=None,
    vence=None,
    sede=None,
):
    from apps.facturas.models import Factura

    hoy = timezone.now().date()
    return Factura.objects.create(
        numero=f"FV-{n}",
        consecutivo=n,
        naturaleza=naturaleza,
        estado=estado,
        estado_pago=estado_pago,
        fecha_emision=f"{(emision or hoy).isoformat()}T10:00:00Z",
        fecha_vencimiento=vence or hoy + timedelta(days=30),
        payment_due_date=vence or hoy + timedelta(days=30),
        emisor_nit="900123456",
        emisor_razon_social="Sintel",
        receptor_nit="800111222",
        receptor_razon_social="Cliente",
        subtotal=Decimal(total),
        total=Decimal(total),
        sede=sede,
    )


@pytest.mark.django_db
class TestFacturasExtractor:
    def test_metricas_solo_ventas_aceptadas(self, empresa):
        hoy = timezone.now().date()
        _factura(1, estado_pago="PAGADA", total="119000")
        _factura(2, total="238000")
        _factura(3, total="178500", emision=hoy - timedelta(days=40), vence=hoy - timedelta(days=5))
        _factura(4, estado="RECHAZADA", total="999999")
        # Regresion (bug heredado del CRM): una COMPRA aceptada y sin pagar del
        # mes NO es ingreso ni cartera por cobrar.
        _factura(5, naturaleza="COMPRA", total="5000000")

        dto = FacturasExtractor.extraer_metricas()

        # Mismas cifras que Cartera (auditoria UX 2026-12-20): un solo calculo para los dos.
        from apps.clientes.services.selectors import CarteraSelector

        kpis = CarteraSelector.get_cartera_kpis_facturas_venta()
        assert (dto.total_facturas, dto.facturas_pendientes, dto.facturas_vencidas) == (
            kpis["total_count"],
            kpis["pendiente_count"],
            kpis["vencidas_count"],
        )
        assert dto.total_facturas == 3
        assert dto.facturas_pendientes == 2
        assert dto.facturas_vencidas == 1
        if hoy.day > 1 or (hoy - timedelta(days=40)).month != hoy.month:
            assert dto.ingresos_mes == Decimal("357000.00")
        assert dto.ingresos_promedio == (dto.ingresos_mes / 3).quantize(Decimal("0.01"))

    def test_sin_facturas(self, empresa):
        dto = FacturasExtractor.extraer_metricas()
        assert (dto.total_facturas, dto.facturas_pendientes, dto.ingresos_mes) == (
            0,
            0,
            Decimal("0.00"),
        )


@pytest.mark.django_db
class TestProveedoresExtractor:
    def test_activos_y_cartera_por_pagar(self, empresa):
        from apps.proveedores.models import CuentasPagar, Proveedor

        hoy = timezone.now().date()
        p1 = Proveedor.objects.create(numero_documento="111", razon_social="Uno", activo=True)
        p2 = Proveedor.objects.create(numero_documento="222", razon_social="Dos", activo=True)
        Proveedor.objects.create(numero_documento="333", razon_social="Inactivo", activo=False)
        CuentasPagar.objects.create(
            proveedor=p1,
            numero_factura="FAC-001",
            fecha_emision=hoy,
            fecha_vencimiento=hoy + timedelta(days=30),
            valor_total=Decimal("500000.00"),
            valor_pagado=Decimal("200000.00"),
        )
        CuentasPagar.objects.create(
            proveedor=p2,
            numero_factura="FAC-002",
            fecha_emision=hoy,
            fecha_vencimiento=hoy + timedelta(days=15),
            valor_total=Decimal("300000.00"),
            valor_pagado=Decimal("0.00"),
        )

        dto = ProveedoresExtractor.extraer_metricas()

        assert dto.total_provedores == 2
        assert dto.cartera_pendiente == Decimal("600000.00")
        assert dto.total_gastos == Decimal("800000.00")


@pytest.mark.django_db
class TestClientesExtractor:
    def test_conteos(self, empresa):
        from apps.clientes.models import Cliente

        base = {"tipo_documento": "NIT", "regimen_tributario": "ORDINARIO"}
        Cliente.objects.create(
            numero_documento="1",
            razon_social="A",
            tipo_persona="JURIDICA",
            activo=True,
            es_retenedor=True,
            **base,
        )
        Cliente.objects.create(
            numero_documento="2", razon_social="B", tipo_persona="NATURAL", activo=True, **base
        )
        Cliente.objects.create(
            numero_documento="3", razon_social="C", tipo_persona="JURIDICA", activo=False, **base
        )

        dto = ClientesExtractor.extraer_metricas()

        assert dto.total_clientes == 3
        assert dto.clientes_activos == 2
        assert dto.personas_juridicas == 2
        assert dto.retenedores == 1
        assert dto.nuevos_mes == 3


@pytest.mark.django_db
class TestProyectosExtractor:
    def test_conteos(self, empresa):
        from apps.proyectos.models import Proyecto

        # La fecha local, como el extractor: con la de UTC fallaba de 19:00 a 24:00 en Colombia.
        hoy = timezone.localdate()
        Proyecto.objects.create(
            nombre="P1", estado_tarea="EN_PROCESO", fecha_fin_estimada=hoy - timedelta(days=1)
        )
        Proyecto.objects.create(
            nombre="P2", estado_tarea="PENDIENTE", fecha_fin_estimada=hoy + timedelta(days=10)
        )
        Proyecto.objects.create(nombre="P3", estado_tarea="COMPLETADO")

        dto = ProyectosExtractor.extraer_metricas()

        assert dto.total_proyectos == 3
        assert dto.proyectos_activos == 2
        assert dto.tareas_pendientes == 2
        assert dto.tareas_vencidas == 1


@pytest.mark.django_db
class TestInventarioEmpleadosGastos:
    def test_inventario_bajo_stock_y_valor(self, empresa):
        from apps.inventario.models import Producto

        Producto.objects.create(
            codigo="P1",
            nombre="Cable",
            stock_actual=Decimal("2"),
            stock_minimo=Decimal("5"),
            costo_promedio=Decimal("1000"),
            activo=True,
        )
        Producto.objects.create(
            codigo="P2",
            nombre="Router",
            stock_actual=Decimal("10"),
            stock_minimo=Decimal("1"),
            costo_promedio=Decimal("50000"),
            activo=True,
        )

        dto = InventarioExtractor.extraer_metricas()

        assert dto.total_productos == 2
        assert dto.productos_bajo_stock == 1
        assert dto.valor_inventario == Decimal("502000.00")

    def test_empleados_y_gastos_sin_datos_son_ceros_validos(self, empresa):
        emp = EmpleadosExtractor.extraer_metricas()
        gas = GastosExtractor.extraer_metricas()
        assert (emp.total_empleados, emp.empleados_activos, emp.nominas_pendientes) == (0, 0, 0)
        assert (gas.total_gastos_mes, gas.gastos_anulados) == (Decimal("0.00"), 0)


@pytest.mark.django_db
class TestSedesExtractor:
    def test_ingresos_por_sede_y_sin_sede(self, empresa):
        from apps.empresa.models import Sede

        norte = Sede.objects.create(nombre="Norte")
        Sede.objects.create(nombre="Sur")
        _factura(1, total="100000", sede=norte)
        _factura(2, total="50000")  # sin sede
        _factura(3, naturaleza="COMPRA", total="70000", sede=norte)  # no es ingreso

        filas = {f.sede_nombre: f for f in SedesExtractor.extraer_kpis()}

        assert filas["Norte"].ingresos_total == Decimal("100000.00")
        assert filas["Norte"].margen == Decimal("100000.00")
        assert filas["Sur"].ingresos_total == Decimal("0.00")
        assert filas["Sin sede asignada"].ingresos_total == Decimal("50000.00")
