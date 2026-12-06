"""Boton «Sincronizar con Facturas» de Cuentas por pagar y Compras: vincula el proveedor registrado
despues, crea la CxP con certeza, nunca crea terceros, es idempotente y respeta los roles."""

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.sincronizacion_facturas import SincronizacionCxPConFacturas

pytestmark = pytest.mark.django_db

URL_CXP = "/api/v1/proveedores/cuentas-pagar/sincronizar-facturas/"
URL_COMPRAS = "/api/v1/compras/sincronizar-facturas/"


def _compra(numero, nit, **extra):
    datos = {
        "numero": numero,
        "consecutivo": int("".join(c for c in numero if c.isdigit())),
        "naturaleza": Factura.Naturaleza.COMPRA,
        "tipo": Factura.TipoFactura.FE,
        "estado": Factura.Estado.ACEPTADA,
        "estado_pago": Factura.EstadoPago.NO_PAGADA,
        "emisor_nit": nit,
        "emisor_razon_social": f"Proveedor {nit}",
        "receptor_nit": "900000001",
        "receptor_razon_social": "SINTEL",
        "fecha_emision": timezone.now(),
        "payment_due_date": dt.date.today() + dt.timedelta(days=15),
        "subtotal": Decimal("1000.00"),
        "total": Decimal("1000.00"),
    }
    datos.update(extra)
    return Factura.objects.create(**datos)


def _proveedor(nit):
    return Proveedor.objects.create(
        razon_social=f"Proveedor {nit}", numero_documento=nit, tipo_documento="NIT"
    )


def test_vincula_el_proveedor_registrado_despues_y_crea_la_cxp():
    factura = _compra("FC800", "800555001")  # cargada antes de registrar al proveedor
    proveedor = _proveedor("800555001")

    resultado = SincronizacionCxPConFacturas.ejecutar()

    factura.refresh_from_db()
    assert factura.proveedor_uuid == proveedor.uuid
    assert resultado["proveedores_vinculados"] == 1
    assert resultado["creadas"] == 1
    assert CuentasPagar.objects.filter(factura_uuid=factura.uuid, proveedor=proveedor).count() == 1


def test_es_idempotente():
    _compra("FC801", "800555002")
    _proveedor("800555002")

    SincronizacionCxPConFacturas.ejecutar()
    segunda = SincronizacionCxPConFacturas.ejecutar()

    assert segunda["creadas"] == 0
    assert segunda["proveedores_vinculados"] == 0
    assert CuentasPagar.objects.count() == 1


def test_proveedor_inexistente_no_se_crea_y_se_informa():
    _compra("FC802", "800555003")

    resultado = SincronizacionCxPConFacturas.ejecutar()

    assert not Proveedor.objects.filter(numero_documento="800555003").exists()
    assert resultado["creadas"] == 0
    assert resultado["omitidas"]["proveedor_no_registrado"] == 1
    assert resultado["sin_proveedor"][0]["numero"] == "FC802"


def test_notas_credito_y_anuladas_no_generan_cxp():
    _proveedor("800555004")
    _compra("NC803", "800555004", tipo=Factura.TipoFactura.NC)
    _compra("FC804", "800555004", estado=Factura.Estado.ANULADA)

    resultado = SincronizacionCxPConFacturas.ejecutar()

    assert resultado["creadas"] == 0
    assert resultado["omitidas"]["nota_credito"] == 1
    assert resultado["omitidas"]["anulada_o_rechazada"] == 1
    assert CuentasPagar.objects.count() == 0


def test_endpoint_cxp_permisos(api_admin, api_operador, api_visor):
    assert api_admin.post(URL_CXP).status_code == 200
    assert api_operador.post(URL_CXP).status_code == 200
    assert api_visor.post(URL_CXP).status_code == 403


def test_endpoint_compras_crea_cxp_e_informa_facturas_sin_orden(api_admin, api_visor):
    _proveedor("800555005")
    _compra("FC805", "800555005")

    respuesta = api_admin.post(URL_COMPRAS)

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["modulo"] == "compras"
    assert cuerpo["cuentas_por_pagar"]["creadas"] == 1
    assert cuerpo["facturas_sin_orden"] == 1
    assert cuerpo["facturas_con_orden"] == 0
    assert api_visor.post(URL_COMPRAS).status_code == 403
