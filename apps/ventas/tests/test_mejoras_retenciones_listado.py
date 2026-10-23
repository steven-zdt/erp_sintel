"""
Mejoras posteriores al Lote 5 en Ventas:

- El listado de ventas trae `total_retenciones` y `total_a_cobrar` (una consulta por pagina).
- Una venta sincronizada desde una Factura toma las retenciones del cliente al nacer.
"""

from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.contabilidad.models import ConfiguracionRetenciones, Retencion
from apps.facturas.models import Factura, ItemFactura
from apps.ventas.models import Venta
from apps.ventas.services.business_service import VentaBusinessService

VENTAS = "/api/v1/ventas/"
DOC = "800700001"


def _cliente_retenedor():
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=DOC,
        razon_social="Cliente Retenedor SAS",
        regimen_tributario="ORDINARIO",
        es_retenedor=True,
        aplica_retefuente=True,
        retefuente_porcentaje=Decimal("3.5"),
    )
    ConfiguracionRetenciones.objects.create(
        tipo_tercero="CLIENTE",
        nit_tercero=DOC,
        naturaleza="VENTA",
        tipo_retencion="RETEFUENTE",
        porcentaje_por_defecto=Decimal("3.5"),
    )
    return cliente


def _factura():
    factura = Factura.objects.create(
        numero="MJ-1",
        prefijo="MJ",
        consecutivo=1,
        tipo=Factura.TipoFactura.FE,
        naturaleza=Factura.Naturaleza.VENTA,
        estado=Factura.Estado.ACEPTADA,
        fecha_emision="2026-06-20T10:00:00Z",
        fecha_vencimiento="2026-07-20",
        emisor_nit="900123456",
        emisor_razon_social="Empresa",
        receptor_nit=DOC,
        receptor_razon_social="Cliente Retenedor SAS",
        subtotal=Decimal("1000000.00"),
        impuestos=Decimal("190000.00"),
        total=Decimal("1190000.00"),
        cufe="MJCUFE00000000000000001",
    )
    ItemFactura.objects.create(
        factura=factura,
        descripcion="Servicio",
        cantidad=Decimal("1.00"),
        valor_unitario=Decimal("1000000.00"),
        porcentaje_iva=Decimal("19.00"),
        valor_iva=Decimal("190000.00"),
        subtotal=Decimal("1000000.00"),
        total=Decimal("1190000.00"),
        es_servicio=True,
    )
    factura.refresh_from_db()
    return factura


@pytest.mark.django_db
class TestVentaDesdeFactura:
    def test_toma_las_retenciones_del_cliente(self):
        _cliente_retenedor()
        venta = VentaBusinessService.crear_venta_desde_factura(_factura())
        assert venta.estado == Venta.Estado.FACTURADA_DIAN
        retefuente = Retencion.objects.get(
            documento_origen_app="ventas",
            documento_origen_modelo="Venta",
            documento_origen_id=venta.id,
            tipo="RETEFUENTE",
        )
        assert retefuente.monto == Decimal("35000.00")

    def test_cliente_sin_retenciones_no_genera_ninguna(self):
        Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento=DOC,
            razon_social="Cliente Normal SAS",
            regimen_tributario="ORDINARIO",
        )
        venta = VentaBusinessService.crear_venta_desde_factura(_factura())
        assert not Retencion.objects.filter(
            documento_origen_modelo="Venta", documento_origen_id=venta.id
        ).exists()


@pytest.mark.django_db
class TestListadoTotalACobrar:
    def test_listado_incluye_total_a_cobrar_sin_n_mas_uno(
        self, api_admin, django_assert_max_num_queries
    ):
        _cliente_retenedor()
        for i in range(3):
            resp = api_admin.post(
                VENTAS,
                {
                    "cliente": str(Cliente.objects.get(numero_documento=DOC).uuid),
                    "fecha_emision": "2026-06-20",
                    "fecha_vencimiento": "2026-07-20",
                    "items": [
                        {
                            "descripcion": f"Item {i}",
                            "cantidad": "1",
                            "precio_unitario": "1000000",
                            "porcentaje_iva": "19",
                        }
                    ],
                },
                format="json",
            )
            assert resp.status_code == 201, resp.content

        with django_assert_max_num_queries(25):
            resp = api_admin.get(VENTAS)
        assert resp.status_code == 200, resp.content
        filas = resp.json()["results"] if isinstance(resp.json(), dict) else resp.json()
        assert len(filas) == 3
        for fila in filas:
            assert fila["total_retenciones"] == "35000.00"
            assert fila["total_a_cobrar"] == "1155000.00"


@pytest.mark.django_db
def test_detalle_de_venta_muestra_las_retenciones_y_el_total_a_cobrar(api_admin):
    cliente = _cliente_retenedor()
    resp = api_admin.post(
        VENTAS,
        {
            "cliente": str(cliente.uuid),
            "fecha_emision": "2026-06-20",
            "fecha_vencimiento": "2026-07-20",
            "items": [
                {
                    "descripcion": "Servicio",
                    "cantidad": "1",
                    "precio_unitario": "1000000",
                    "porcentaje_iva": "19",
                }
            ],
        },
        format="json",
    )
    uuid = resp.json()["uuid"]
    html = api_admin.get(f"{VENTAS}render-offcanvas/detalle/?uuid={uuid}").content.decode()
    assert "ReteFuente" in html
    assert "Total a cobrar" in html
    assert "1.155.000" in html
