"""
F31.6 -- Migracion de grillas de Inventario (Tabulator -> django-tables2 + HTMX).

Productos, Servicios y Activos Fijos migraron despues a DataTables 3.x (ver
docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md) -- categoria-tabla sigue
siendo la vista HTML completa (django-tables2); producto-tabla/activo-tabla
ahora solo sirven KPIs (kpis_productos.html/kpis_activos.html), el listado
real se verifica via POST /api/v1/inventario/{productos,servicios,activos}/dt/;
servicio-tabla (sin KPIs) se retiro por completo. "movimientos" (Kardex)
queda fuera de alcance -- ver docstring de apps/inventario/tables.py.

No existia cobertura previa para estas vistas (el backend -- tables.py/
views.py -- se habia comiteado sin tests en un pase anterior, commit
60d8a33). FALTA COBERTURA CRITICA -> CREAR (regla de F31: reutilizar >
corregir > consolidar > crear).
"""

from django.urls import reverse

from apps.inventario.models import ActivoFijo, CategoriaItem, Producto, Servicio
from tests.base import SintelTestCase


class InventarioTablasHtmxTests(SintelTestCase):
    def setUp(self):
        super().setUp()

    def test_categoria_tabla_renderiza_categoria_existente(self):
        CategoriaItem.objects.create(nombre="Categoria F31 Test")

        response = self.client.get(reverse("inventario:categoria-tabla"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Categoria F31 Test")
        self.assertContains(response, "btn-edit-categoria")
        self.assertContains(response, "btn-delete-categoria")

    def test_categoria_tabla_boton_acciones_usa_uuid_no_id(self):
        """
        Regresion: el JS legacy (pre-migracion) enviaba data-id=<int PK> a
        endpoints que exigen uuid (get_object()/service_categoria_get_offcanvas_context
        usan CategoriaItemSelector.get_detail(categoria_uuid=...)) -- un bug
        WRONG_LOOKUP real, nunca antes visible porque el boton nunca se habia
        probado. La tabla server-rendered ya usa data-uuid (tables.py); este
        test fija el contrato para que no regrese a data-id.
        """
        cat = CategoriaItem.objects.create(nombre="Categoria UUID Test")

        response = self.client.get(reverse("inventario:categoria-tabla"))

        self.assertContains(response, f'data-uuid="{cat.uuid}"')

    def test_producto_tabla_renderiza_kpis(self):
        """Producto migro a DataTables (ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md) -- esta vista ya
        solo sirve los KPIs (kpis_productos.html); el listado real se
        verifica en test_dt_producto_contrato_basico (POST /api/v1/inventario/productos/dt/)."""
        Producto.objects.create(
            codigo="SKU-F31",
            nombre="Producto F31 Test",
            stock_actual=10,
            stock_minimo=2,
            precio_venta=1000,
            costo_promedio=500,
        )

        response = self.client.get(reverse("inventario:producto-tabla"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Valor del inventario")

    def test_dt_producto_contrato_basico(self):
        Producto.objects.create(
            codigo="SKU-F31",
            nombre="Producto F31 Test",
            stock_actual=10,
            stock_minimo=2,
            precio_venta=1000,
            costo_promedio=500,
        )

        payload = {
            "draw": 1,
            "start": 0,
            "length": 10,
            "search": {"value": ""},
            "order": [],
            "columns": [],
        }
        response = self.client.post(
            "/api/v1/inventario/productos/dt/", data=payload, content_type="application/json"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        nombres = [row["nombre"] for row in body["data"]]
        self.assertIn("Producto F31 Test", nombres)
        # id (uuid) presente para las acciones de fila (btn-ver-kardex/editar/eliminar)
        self.assertTrue(all(row.get("id") for row in body["data"]))

    def test_dt_servicio_contrato_basico(self):
        Servicio.objects.create(codigo="SRV-F31", nombre="Servicio F31 Test")

        payload = {
            "draw": 1,
            "start": 0,
            "length": 10,
            "search": {"value": ""},
            "order": [],
            "columns": [],
        }
        response = self.client.post(
            "/api/v1/inventario/servicios/dt/", data=payload, content_type="application/json"
        )

        self.assertEqual(response.status_code, 200)
        nombres = [row["nombre"] for row in response.json()["data"]]
        self.assertIn("Servicio F31 Test", nombres)

    def test_activo_tabla_renderiza_kpis(self):
        """Activo Fijo migro a DataTables (ver
        docs/remediation/DATATABLES_PILOT_VENTAS_STATUS.md) -- esta vista ya
        solo sirve los KPIs (kpis_activos.html); el listado real se verifica
        en test_dt_activo_contrato_basico (POST /api/v1/inventario/activos/dt/)."""
        ActivoFijo.objects.create(
            codigo="ACT-F31",
            nombre="Activo F31 Test",
            estado="ACTIVO",
        )

        response = self.client.get(reverse("inventario:activo-tabla"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "En Uso")

    def test_dt_activo_contrato_basico(self):
        ActivoFijo.objects.create(
            codigo="ACT-F31",
            nombre="Activo F31 Test",
            estado="ACTIVO",
        )

        payload = {
            "draw": 1,
            "start": 0,
            "length": 10,
            "search": {"value": ""},
            "order": [],
            "columns": [],
        }
        response = self.client.post(
            "/api/v1/inventario/activos/dt/", data=payload, content_type="application/json"
        )

        self.assertEqual(response.status_code, 200)
        nombres = [row["nombre"] for row in response.json()["data"]]
        self.assertIn("Activo F31 Test", nombres)

    def test_categoria_tabla_filtra_por_busqueda(self):
        CategoriaItem.objects.create(nombre="Electrodomesticos")
        CategoriaItem.objects.create(nombre="Ferreteria")

        response = self.client.get(reverse("inventario:categoria-tabla"), {"q": "Electro"})

        self.assertContains(response, "Electrodomesticos")
        self.assertNotContains(response, "Ferreteria")
