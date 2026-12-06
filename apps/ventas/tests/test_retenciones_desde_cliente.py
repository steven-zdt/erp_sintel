"""
Retenciones capturadas al crear el cliente (segun su RUT) y aplicadas a Ventas / Gastos:

- El cliente guarda si es retenedor y los porcentajes de ReteFuente, ReteICA y ReteIVA; se valida
  (aplica => porcentaje 1-100; no retenedor => todo en 0) y se refleja en
  `contabilidad.ConfiguracionRetenciones` (CLIENTE / VENTA).
- Una venta en BORRADOR calcula sus retenciones con esa configuracion: ReteFuente y ReteICA sobre
  el subtotal, ReteIVA sobre el IVA; el detalle muestra los montos y el total a cobrar.
- Si el cliente cambia sus retenciones, sus ventas en BORRADOR se recalculan; anular las borra.
- Editar otro dato del cliente (PATCH parcial) no reinicia las retenciones.
- El proveedor hace lo mismo hacia Gastos (PROVEEDOR / COMPRA).
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.contabilidad.models import ConfiguracionRetenciones, Retencion
from apps.contabilidad.services.retenciones_service import RetencionesService
from apps.ventas.models import Venta

CLIENTES = "/api/v1/clientes/"
VENTAS = "/api/v1/ventas/"
HOY = dt.date.today()

RET = {
    "es_retenedor": True,
    "aplica_retefuente": True,
    "retefuente_porcentaje": "3.50",
    "aplica_reteica": True,
    "reteica_porcentaje": "0.966",
    "aplica_reteiva": True,
    "reteiva_porcentaje": "15.00",
}


def _cliente_payload(doc="800400001", **extra):
    return {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "numero_documento": doc,
        "razon_social": "Cliente Retenedor",
        "regimen_tributario": "ORDINARIO",
        "activo": True,
        **extra,
    }


def _post(client, ruta, cuerpo):
    return client.post(ruta, data=cuerpo, content_type="application/json")


def _patch(client, ruta, cuerpo):
    return client.patch(ruta, data=cuerpo, content_type="application/json")


def _venta(client, cliente):
    resp = _post(
        client,
        VENTAS,
        {
            "cliente": str(cliente.uuid),
            "fecha_emision": str(HOY),
            "fecha_vencimiento": str(HOY + dt.timedelta(days=30)),
            "items": [
                {
                    "descripcion": "Servicio",
                    "cantidad": "1",
                    "precio_unitario": "1000000",
                    "porcentaje_iva": "19",
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.content
    return Venta.objects.get(uuid=resp.json()["uuid"])


@pytest.fixture
def api(client, admin_user, empresa):
    client.force_login(admin_user)
    return client


@pytest.mark.django_db
class TestCapturaEnElCliente:
    def test_crear_cliente_retenedor_sincroniza_la_configuracion(self, api):
        resp = _post(api, CLIENTES, _cliente_payload(**RET))
        assert resp.status_code in (200, 201), resp.content
        cfg = RetencionesService.obtener_retenciones_desde_tercero("800400001", "CLIENTE", "VENTA")
        assert cfg["retefuente_porcentaje"] == Decimal("3.50")
        assert cfg["reteica_porcentaje"] == Decimal("0.966")  # 9,66 por mil, sin redondear
        assert cfg["reteiva_porcentaje"] == Decimal("15.00")
        assert (
            ConfiguracionRetenciones.objects.filter(
                tipo_tercero="CLIENTE", nit_tercero="800400001", naturaleza="VENTA"
            ).count()
            == 3
        )

    def test_cliente_no_retenedor_queda_en_cero(self, api):
        # envia porcentajes pero no es retenedor: se limpian
        resp = _post(api, CLIENTES, _cliente_payload(**{**RET, "es_retenedor": False}))
        assert resp.status_code in (200, 201), resp.content
        cliente = Cliente.objects.get(numero_documento="800400001")
        assert not cliente.aplica_retefuente and cliente.retefuente_porcentaje == 0
        cfg = RetencionesService.obtener_retenciones_desde_tercero("800400001", "CLIENTE", "VENTA")
        assert not cfg["aplica_retefuente"] and not cfg["aplica_reteiva"]

    @pytest.mark.parametrize(
        "cambio",
        [
            {"retefuente_porcentaje": "0"},  # aplica sin porcentaje
            {"retefuente_porcentaje": "150"},
            {"reteiva_porcentaje": "-5"},
        ],
    )
    def test_porcentajes_invalidos_se_rechazan(self, api, cambio):
        resp = _post(api, CLIENTES, _cliente_payload(**{**RET, **cambio}))
        assert 400 <= resp.status_code < 500, resp.content
        assert not Cliente.objects.filter(numero_documento="800400001").exists()

    def test_editar_otro_dato_no_reinicia_las_retenciones(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        cliente = Cliente.objects.get(numero_documento="800400001")
        resp = _patch(api, f"{CLIENTES}{cliente.uuid}/", {"email": "nuevo@ejemplo.com"})
        assert resp.status_code == 200, resp.content
        cliente.refresh_from_db()
        assert cliente.es_retenedor and cliente.aplica_retefuente
        assert cliente.retefuente_porcentaje == Decimal("3.50")

    def test_dejar_de_ser_retenedor_pone_todo_en_cero(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        cliente = Cliente.objects.get(numero_documento="800400001")
        resp = _patch(api, f"{CLIENTES}{cliente.uuid}/", {"es_retenedor": False})
        assert resp.status_code == 200, resp.content
        cliente.refresh_from_db()
        assert not cliente.aplica_reteica and cliente.reteica_porcentaje == 0
        cfg = RetencionesService.obtener_retenciones_desde_tercero("800400001", "CLIENTE", "VENTA")
        assert not cfg["aplica_retefuente"]


@pytest.mark.django_db
class TestAplicadasEnVentas:
    def test_venta_calcula_las_retenciones_del_cliente(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        cliente = Cliente.objects.get(numero_documento="800400001")
        venta = _venta(api, cliente)

        por_tipo = {
            r.tipo: r
            for r in Retencion.objects.filter(
                documento_origen_app="ventas",
                documento_origen_modelo="Venta",
                documento_origen_id=venta.id,
            )
        }
        assert por_tipo["RETEFUENTE"].monto == Decimal("35000.00")
        assert por_tipo["RETEFUENTE"].base == Decimal("1000000.00")
        assert por_tipo["RETEICA"].monto == Decimal("9660.00")  # 9,66 por mil de 1.000.000
        assert por_tipo["RETEIVA"].monto == Decimal("28500.00")  # 15 % de 190.000 de IVA
        assert all(r.naturaleza == "VENTA" for r in por_tipo.values())

        detalle = api.get(f"{VENTAS}{venta.uuid}/").json()
        assert detalle["retefuente"] == "35000.00"
        assert detalle["reteiva"] == "28500.00"
        assert detalle["total_retenciones"] == "73160.00"
        assert detalle["total_neto"] == "1190000.00"
        assert detalle["total_a_cobrar"] == "1116840.00"

    def test_cliente_sin_retenciones_cobra_el_total(self, api):
        _post(api, CLIENTES, _cliente_payload(doc="800400002"))
        venta = _venta(api, Cliente.objects.get(numero_documento="800400002"))
        assert not Retencion.objects.filter(documento_origen_id=venta.id).exists()
        detalle = api.get(f"{VENTAS}{venta.uuid}/").json()
        assert detalle["total_retenciones"] == "0.00"
        assert detalle["total_a_cobrar"] == detalle["total_neto"]

    def test_cambio_en_el_cliente_recalcula_ventas_en_borrador(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        cliente = Cliente.objects.get(numero_documento="800400001")
        venta = _venta(api, cliente)
        _patch(api, f"{CLIENTES}{cliente.uuid}/", {"retefuente_porcentaje": "10"})
        retefuente = Retencion.objects.get(
            documento_origen_id=venta.id, documento_origen_modelo="Venta", tipo="RETEFUENTE"
        )
        assert retefuente.monto == Decimal("100000.00")

    def test_editar_la_venta_recalcula_y_no_duplica(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        cliente = Cliente.objects.get(numero_documento="800400001")
        venta = _venta(api, cliente)
        resp = _patch(
            api,
            f"{VENTAS}{venta.uuid}/",
            {
                "items": [
                    {
                        "descripcion": "Servicio",
                        "cantidad": "2",
                        "precio_unitario": "1000000",
                        "porcentaje_iva": "19",
                    }
                ]
            },
        )
        assert resp.status_code == 200, resp.content
        filas = Retencion.objects.filter(
            documento_origen_id=venta.id, documento_origen_modelo="Venta"
        )
        assert filas.count() == 3
        assert filas.get(tipo="RETEFUENTE").monto == Decimal("70000.00")

    def test_anular_la_venta_elimina_sus_retenciones(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        venta = _venta(api, Cliente.objects.get(numero_documento="800400001"))
        resp = api.post(f"{VENTAS}{venta.uuid}/anular/")
        assert resp.status_code == 200, resp.content
        assert not Retencion.objects.filter(
            documento_origen_id=venta.id, documento_origen_modelo="Venta"
        ).exists()

    def test_venta_facturada_conserva_su_foto(self, api):
        _post(api, CLIENTES, _cliente_payload(**RET))
        cliente = Cliente.objects.get(numero_documento="800400001")
        venta = _venta(api, cliente)
        Venta.objects.filter(pk=venta.pk).update(estado=Venta.Estado.FACTURADA_DIAN)
        _patch(api, f"{CLIENTES}{cliente.uuid}/", {"retefuente_porcentaje": "10"})
        retefuente = Retencion.objects.get(
            documento_origen_id=venta.id, documento_origen_modelo="Venta", tipo="RETEFUENTE"
        )
        assert retefuente.monto == Decimal("35000.00")


@pytest.mark.django_db
class TestProveedorHaciaGastos:
    def test_proveedor_retenedor_sincroniza_hacia_gastos(self, api):
        resp = _post(
            api,
            "/api/v1/proveedores/",
            {
                "tipo_persona": "JURIDICA",
                "tipo_documento": "NIT",
                "numero_documento": "900500001",
                "razon_social": "Proveedor Retenido",
                "regimen_tributario": "ORDINARIO",
                "tipos_suministro": ["MATERIALES"],
                "activo": True,
                "representante": {
                    "numero_documento": "10203040",
                    "nombre_completo": "Rep Legal",
                },
                **RET,
            },
        )
        assert resp.status_code in (200, 201), resp.content
        cfg = RetencionesService.obtener_retenciones_desde_tercero(
            "900500001", "PROVEEDOR", "COMPRA"
        )
        assert cfg["retefuente_porcentaje"] == Decimal("3.50")
        assert cfg["reteiva_porcentaje"] == Decimal("15.00")
