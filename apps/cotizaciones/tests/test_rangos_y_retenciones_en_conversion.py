"""
Regresiones de la pasada de flujos de Cotizaciones:

- IVA, AIU, dias y los valores de cada item se validan por rango (antes IVA -5 o 500, cantidad 0
  o negativa, costo/utilidad negativos se aceptaban y descuadraban el total).
- Una cotizacion APROBADA convertida a venta aplica las retenciones configuradas en el cliente.
"""

from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.contabilidad.models import Retencion
from apps.contabilidad.services.retenciones_service import RetencionesService
from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion
from apps.ventas.models import Venta

COT = "/api/v1/cotizaciones/"
ITEMS = "/api/v1/cotizaciones/items/"


def _item(**extra):
    return {
        "tipo_item": "PRODUCTO",
        "descripcion": "x",
        "cantidad": "2",
        "costo_unitario": "1000",
        "porcentaje_utilidad": "50",
        "orden": 1,
        **extra,
    }


@pytest.fixture
def contexto(db):
    cliente = Cliente.objects.create(
        razon_social="Cliente Cot",
        tipo_documento="CC",
        numero_documento="700100",
        activo=True,
        es_retenedor=True,
        aplica_retefuente=True,
        retefuente_porcentaje=Decimal("3.50"),
    )
    RetencionesService.sincronizar_configuracion_tercero(
        tercero=cliente, tipo_tercero="CLIENTE", naturaleza="VENTA"
    )
    config = ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Cfg", es_activo=True, dias_validez=15, prefijo_secuencia="T-"
    )
    return cliente, config


def _cuerpo(contexto, **extra):
    cliente, config = contexto
    return {
        "cliente": str(cliente.uuid),
        "configuracion": config.id,
        "iva_porcentaje": "19",
        "items": [_item()],
        **extra,
    }


@pytest.mark.django_db
class TestRangos:
    @pytest.mark.parametrize(
        "cambio",
        [
            {"iva_porcentaje": "-5"},
            {"iva_porcentaje": "500"},
            {"porcentaje_aiu_admin": "-1"},
            {"porcentaje_aiu_utilidad": "200"},
            {"dias_totales": -3},
            {"items": [_item(cantidad="0")]},
            {"items": [_item(cantidad="-1")]},
            {"items": [_item(costo_unitario="-10")]},
            {"items": [_item(porcentaje_utilidad="-10")]},
        ],
    )
    def test_alta_con_valores_fuera_de_rango_es_400(self, api_admin, contexto, cambio):
        resp = api_admin.post(COT, _cuerpo(contexto, **cambio), format="json")
        assert resp.status_code == 400, resp.content
        assert not Cotizacion.objects.exists()

    def test_item_suelto_con_cantidad_negativa_es_400(self, api_admin, contexto):
        creada = api_admin.post(COT, _cuerpo(contexto), format="json")
        assert creada.status_code == 201, creada.content
        cot = Cotizacion.objects.get(uuid=creada.json()["uuid"])
        item = cot.items.first()
        resp = api_admin.patch(f"{ITEMS}{item.uuid}/", {"cantidad": "-3"}, format="json")
        assert resp.status_code == 400, resp.content
        item.refresh_from_db()
        assert item.cantidad == Decimal("2.00")

    def test_valores_validos_calculan_el_total(self, api_admin, contexto):
        resp = api_admin.post(
            COT,
            _cuerpo(contexto, porcentaje_aiu_admin="10", porcentaje_aiu_utilidad="5"),
            format="json",
        )
        assert resp.status_code == 201, resp.content
        # Con % AIU y sin la marca se deduce la modalidad AIU (regla 2026-11-18: A/I/U sobre los
        # items con IVA, IVA solo sobre la utilidad): 2 x 1000 x 1,5 = 3000; con IVA 3570;
        # A 10 % = 357; U 5 % = 178,50; IVA 19 % de la utilidad = 33,92 -> 4139,42
        assert resp.json()["total_con_impuestos"] == "4139.42"


@pytest.mark.django_db
def test_convertir_a_venta_aplica_las_retenciones_del_cliente(api_admin, contexto):
    creada = api_admin.post(COT, _cuerpo(contexto), format="json")
    cot = Cotizacion.objects.get(uuid=creada.json()["uuid"])
    Cotizacion.objects.filter(pk=cot.pk).update(estado="APROBADA")

    resp = api_admin.post(f"{COT}{cot.uuid}/convertir-a-venta/")
    assert resp.status_code == 201, resp.content
    venta = Venta.objects.get(cotizacion_uuid=cot.uuid)
    retefuente = Retencion.objects.get(
        documento_origen_app="ventas",
        documento_origen_modelo="Venta",
        documento_origen_id=venta.id,
        tipo="RETEFUENTE",
    )
    assert retefuente.monto == Decimal("105.00")  # 3,5 % de 3.000
