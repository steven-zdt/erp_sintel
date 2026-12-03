"""
Pasada de flujos de Ventas (plan_accion_logicanegocio.md):

- Resolucion de facturacion: vigencia coherente, una sola vigente por tipo, numeracion inmutable
  con ventas asociadas, consecutivo_actual nunca lo fija el cliente.
- Venta: ninguna entrada invalida llega como 500 (uuid mal formado, cantidad <= 0, IVA fuera de
  0-100, vencimiento anterior a la emision, cliente inactivo, montos fuera de columna).
- El cliente de una venta no se cambia por PATCH (el formulario lo reenvia sin cambios).
- Vincular factura: una venta anulada no se resucita; la factura debe ser del cliente de la venta.
- Gestion de pago: valores fuera del catalogo se rechazan.
- Reporte ventas.resumen: el filtro por fechas no da 500 y las ventas anuladas no suman.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.facturas.models import Factura
from apps.ventas.models import ResolucionFacturacion, Venta

VEN = "/api/v1/ventas/"
RES = VEN + "resoluciones/"
HOY = dt.date.today()


@pytest.fixture
def cliente(db):
    return Cliente.objects.create(
        razon_social="Cliente Ventas", tipo_documento="CC", numero_documento="1001001", activo=True
    )


def _item(**extra):
    return {
        "descripcion": "Item",
        "cantidad": "1",
        "precio_unitario": "10000",
        "porcentaje_iva": "19",
        **extra,
    }


def _venta_payload(cli, /, **extra):
    cuerpo = {
        "cliente": str(cli.uuid),
        "fecha_emision": str(HOY),
        "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
        "items": [_item()],
    }
    cuerpo.update(extra)
    return cuerpo


def _crear_venta(api, cliente, **extra):
    resp = api.post(VEN, _venta_payload(cliente, **extra), format="json")
    assert resp.status_code == 201, resp.content
    return Venta.objects.get(uuid=resp.json()["uuid"])


def _factura(numero, receptor_nit, naturaleza="VENTA", estado_pago="NO_PAGADA"):
    return Factura.objects.create(
        numero=numero,
        prefijo="VT",
        consecutivo=1,
        tipo="FE",
        naturaleza=getattr(Factura.Naturaleza, naturaleza),
        estado=Factura.Estado.ACEPTADA,
        estado_pago=estado_pago,
        fecha_emision=HOY,
        emisor_nit="900123456",
        emisor_razon_social="E",
        receptor_nit=receptor_nit,
        receptor_razon_social="R",
        subtotal=Decimal("100000"),
        impuestos=Decimal("19000"),
        total=Decimal("119000"),
        cufe=f"cufe-{numero}",
    )


def _resolucion_payload(**extra):
    return {
        "numero_resolucion": "RES-V-1",
        "prefijo": "VT",
        "tipo": "FE",
        "fecha_resolucion": f"{HOY.year}-01-01",
        "fecha_desde": f"{HOY.year}-01-01",
        "fecha_hasta": f"{HOY.year + 2}-12-31",
        "rango_desde": 1,
        "rango_hasta": 50,
        "vigente": True,
        **extra,
    }


@pytest.mark.django_db
class TestResolucion:
    def test_vigencia_invertida_se_rechaza(self, api_admin):
        resp = api_admin.post(
            RES,
            _resolucion_payload(fecha_hasta=f"{HOY.year - 1}-12-31"),
            format="json",
        )

        assert 400 <= resp.status_code < 500, resp.content
        assert not ResolucionFacturacion.objects.exists()

    def test_una_sola_vigente_por_tipo(self, api_admin):
        a = api_admin.post(RES, _resolucion_payload(), format="json").json()
        b = api_admin.post(
            RES, _resolucion_payload(numero_resolucion="RES-V-2", prefijo="VU"), format="json"
        ).json()
        pos = api_admin.post(
            RES,
            _resolucion_payload(numero_resolucion="RES-V-POS", prefijo="PV", tipo="POS"),
            format="json",
        ).json()

        vigentes = {r.numero_resolucion: r.vigente for r in ResolucionFacturacion.objects.all()}
        assert vigentes == {"RES-V-1": False, "RES-V-2": True, "RES-V-POS": True}

        api_admin.patch(f"{RES}{a['uuid']}/", {"vigente": True}, format="json")
        assert ResolucionFacturacion.objects.get(uuid=b["uuid"]).vigente is False
        assert ResolucionFacturacion.objects.get(uuid=pos["uuid"]).vigente is True

    def test_consecutivo_actual_no_lo_fija_el_cliente(self, api_admin):
        res = api_admin.post(RES, _resolucion_payload(), format="json").json()

        api_admin.patch(f"{RES}{res['uuid']}/", {"consecutivo_actual": 40}, format="json")

        assert ResolucionFacturacion.objects.get(uuid=res["uuid"]).consecutivo_actual == 1

    def test_mover_rango_desde_sin_ventas_mueve_el_consecutivo(self, api_admin):
        res = api_admin.post(RES, _resolucion_payload(), format="json").json()

        resp = api_admin.patch(f"{RES}{res['uuid']}/", {"rango_desde": 10}, format="json")

        assert resp.status_code == 200, resp.content
        assert ResolucionFacturacion.objects.get(uuid=res["uuid"]).consecutivo_actual == 10

    def test_no_se_recorta_el_rango_por_debajo_de_lo_asignado(self, api_admin):
        res = api_admin.post(RES, _resolucion_payload(), format="json").json()
        ResolucionFacturacion.objects.filter(uuid=res["uuid"]).update(consecutivo_actual=21)

        recorte = api_admin.patch(f"{RES}{res['uuid']}/", {"rango_hasta": 15}, format="json")
        ampliar = api_admin.patch(f"{RES}{res['uuid']}/", {"rango_hasta": 20}, format="json")

        assert recorte.status_code == 400, recorte.content
        assert ampliar.status_code == 200, ampliar.content

    def test_con_ventas_no_cambia_la_numeracion(self, api_admin, cliente):
        res = api_admin.post(RES, _resolucion_payload(), format="json").json()
        venta = _crear_venta(api_admin, cliente)
        Venta.objects.filter(pk=venta.pk).update(
            resolucion=ResolucionFacturacion.objects.get(uuid=res["uuid"])
        )

        for cuerpo in ({"prefijo": "ZZ"}, {"rango_desde": 5}, {"numero_resolucion": "OTRA"}):
            resp = api_admin.patch(f"{RES}{res['uuid']}/", cuerpo, format="json")
            assert resp.status_code == 400, (cuerpo, resp.content)
        assert (
            api_admin.patch(f"{RES}{res['uuid']}/", {"rango_hasta": 99}, format="json").status_code
            == 200
        )
        # Eliminarla si se permite (2026-11-30): la venta se conserva sin la resolucion.
        assert api_admin.delete(f"{RES}{res['uuid']}/").status_code == 200
        venta.refresh_from_db()
        assert venta.resolucion_id is None


@pytest.mark.django_db
class TestVentaEntradas:
    @pytest.mark.parametrize(
        "cambio",
        [
            {"cliente": "no-es-uuid"},
            {"cliente": ""},
            {"items": [_item(cantidad="0")]},
            {"items": [_item(cantidad="-3")]},
            {"items": [_item(porcentaje_iva="-5")]},
            {"items": [_item(porcentaje_iva="150")]},
            {"items": [_item(precio_unitario="99999999999999999999")]},
            {"items": [_item(cantidad="100000000")]},
            {"items": [_item(cantidad="abc")]},
            {"items": [_item(producto_id="no-es-uuid")]},
            {"items": [_item(producto_id="00000000-0000-0000-0000-000000000000")]},
            {"fecha_vencimiento": str(HOY - dt.timedelta(days=5))},
            {"fecha_emision": "no-es-fecha"},
            {"proyecto": "no-es-uuid"},
        ],
    )
    def test_entradas_invalidas_dan_400_y_no_crean_ventas(self, api_admin, cliente, cambio):
        resp = api_admin.post(VEN, _venta_payload(cliente, **cambio), format="json")

        assert resp.status_code == 400, (cambio, resp.status_code, resp.content)
        assert not Venta.objects.exists()

    def test_un_item_no_puede_ser_producto_y_servicio(self, api_admin, cliente):
        from apps.inventario.models import Producto, Servicio

        prod = Producto.objects.create(codigo="P-V", nombre="p", stock_actual=Decimal("5"))
        serv = Servicio.objects.create(codigo="S-V", nombre="s", precio_venta=1000)

        resp = api_admin.post(
            VEN,
            _venta_payload(
                cliente, items=[_item(producto_id=str(prod.uuid), servicio_id=str(serv.uuid))]
            ),
            format="json",
        )

        assert resp.status_code == 400, resp.content

    def test_cliente_inactivo_se_rechaza(self, api_admin, cliente):
        Cliente.objects.filter(pk=cliente.pk).update(activo=False)

        resp = api_admin.post(VEN, _venta_payload(cliente), format="json")

        assert resp.status_code == 400, resp.content
        assert "inactivo" in resp.text

    def test_cantidad_decimal_y_borde_de_iva_validos(self, api_admin, cliente):
        resp = api_admin.post(
            VEN,
            _venta_payload(
                cliente,
                items=[_item(cantidad="1.5", precio_unitario="1000", porcentaje_iva="100")],
            ),
            format="json",
        )

        assert resp.status_code == 201, resp.content
        assert Decimal(resp.json()["total_neto"]) == Decimal("3000.00")


@pytest.mark.django_db
class TestVentaEdicion:
    def test_cambiar_el_cliente_se_rechaza_y_reenviarlo_igual_se_acepta(self, api_admin, cliente):
        otro = Cliente.objects.create(
            razon_social="Otro", tipo_documento="CC", numero_documento="2002002", activo=True
        )
        venta = _crear_venta(api_admin, cliente)
        url = f"{VEN}{venta.uuid}/"

        cambio = api_admin.patch(url, {"cliente": str(otro.uuid)}, format="json")
        igual = api_admin.patch(
            url, {"cliente": str(cliente.uuid), "observaciones": "editada"}, format="json"
        )

        assert cambio.status_code == 400, cambio.content
        assert igual.status_code == 200, igual.content
        venta.refresh_from_db()
        assert venta.cliente_id == cliente.id
        assert venta.observaciones == "editada"

    def test_vencimiento_anterior_a_la_emision_se_rechaza_al_editar(self, api_admin, cliente):
        venta = _crear_venta(api_admin, cliente)

        resp = api_admin.patch(
            f"{VEN}{venta.uuid}/",
            {"fecha_vencimiento": str(HOY - dt.timedelta(days=1))},
            format="json",
        )

        assert resp.status_code == 400, resp.content

    def test_editar_la_emision_valida_contra_el_vencimiento_guardado(self, api_admin, cliente):
        venta = _crear_venta(api_admin, cliente)

        resp = api_admin.patch(
            f"{VEN}{venta.uuid}/",
            {"fecha_emision": str(HOY + dt.timedelta(days=60))},
            format="json",
        )

        assert resp.status_code == 400, resp.content


@pytest.mark.django_db
class TestVincularFactura:
    def test_una_venta_anulada_no_se_resucita(self, api_admin, cliente):
        venta = _crear_venta(api_admin, cliente)
        api_admin.post(f"{VEN}{venta.uuid}/anular/")
        factura = _factura("F-V-1", "1001001")

        resp = api_admin.post(
            f"{VEN}{venta.uuid}/vincular-factura/",
            {"factura_uuid": str(factura.uuid)},
            format="json",
        )

        assert resp.status_code == 409, resp.content
        venta.refresh_from_db()
        assert venta.estado == "ANULADA"
        assert venta.factura_asociada_id is None

    def test_la_factura_debe_ser_del_cliente(self, api_admin, cliente):
        venta = _crear_venta(api_admin, cliente)
        factura = _factura("F-V-2", "9999999")

        resp = api_admin.post(
            f"{VEN}{venta.uuid}/vincular-factura/",
            {"factura_uuid": str(factura.uuid)},
            format="json",
        )

        assert resp.status_code == 422, resp.content
        venta.refresh_from_db()
        assert venta.factura_asociada_id is None

    @pytest.mark.parametrize("nit_factura", ["1001001", "1001001-5", "10010015"])
    def test_el_mismo_cliente_vincula_con_o_sin_digito_de_verificacion(
        self, api_admin, cliente, nit_factura
    ):
        venta = _crear_venta(api_admin, cliente)
        factura = _factura(f"F-V-{nit_factura}", nit_factura)

        resp = api_admin.post(
            f"{VEN}{venta.uuid}/vincular-factura/",
            {"factura_uuid": str(factura.uuid)},
            format="json",
        )

        assert resp.status_code == 200, resp.content
        assert resp.json()["estado"] == "FACTURADA_DIAN"

    def test_gestion_de_pago_rechaza_valores_fuera_del_catalogo(self, api_admin, cliente):
        venta = _crear_venta(api_admin, cliente)
        factura = _factura("F-V-3", "1001001")
        api_admin.post(
            f"{VEN}{venta.uuid}/vincular-factura/",
            {"factura_uuid": str(factura.uuid)},
            format="json",
        )

        malo = api_admin.patch(
            f"{VEN}{venta.uuid}/gestion-pago/", {"estado_pago": "INVENTADO"}, format="json"
        )
        bueno = api_admin.patch(
            f"{VEN}{venta.uuid}/gestion-pago/",
            {"estado_pago": "PAGADA", "fecha_pago": str(HOY)},
            format="json",
        )

        assert malo.status_code == 400, malo.content
        # El estado de pago de una venta lo escribe Cartera: la gestion manual lo rechaza.
        assert bueno.status_code == 400, bueno.content
        factura.refresh_from_db()
        assert factura.estado_pago == "NO_PAGADA"


@pytest.mark.django_db
class TestReporteVentas:
    def _query(self, api, **filtros):
        return api.post(
            "/api/v1/reporting/query/",
            {
                "dataset_id": "ventas.resumen",
                "group_by": ["cliente"],
                "measures": ["cantidad_ventas", "total"],
                "filters": filtros,
            },
            format="json",
        )

    def test_el_filtro_por_fechas_no_da_500(self, api_admin, cliente):
        _crear_venta(api_admin, cliente)

        resp = self._query(api_admin, fecha_inicio=str(HOY), fecha_fin=str(HOY))

        assert resp.status_code == 200, resp.content
        assert resp.json()["totals"]["cantidad_ventas"] == 1

    def test_las_ventas_anuladas_no_suman(self, api_admin, cliente):
        _crear_venta(api_admin, cliente)
        anulada = _crear_venta(api_admin, cliente)
        api_admin.post(f"{VEN}{anulada.uuid}/anular/")

        normal = self._query(api_admin).json()["totals"]
        solo_anuladas = self._query(api_admin, estado="ANULADA").json()["totals"]

        assert normal["cantidad_ventas"] == 1
        assert Decimal(str(normal["total"])) == Decimal("11900.00")
        assert solo_anuladas["cantidad_ventas"] == 1
