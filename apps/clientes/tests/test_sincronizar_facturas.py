"""Boton «Sincronizar con Facturas» de Cartera: vincula el cliente registrado despues, registra las
vencidas, salda las pagadas, no crea terceros, es idempotente y solo lo ejecuta ADMIN/OPERADOR."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.sincronizacion_facturas import SincronizacionCarteraConFacturas
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

URL = "/api/v1/clientes/cartera/sincronizar-facturas/"


def _venta(numero, nit, *, hace_dias=60, due_hace=30, cliente=None, **extra):
    emision = datetime.combine(date.today() - timedelta(days=hace_dias), time(12), UTC)
    datos = {
        "numero": numero,
        "consecutivo": int("".join(c for c in numero if c.isdigit())),
        "naturaleza": Factura.Naturaleza.VENTA,
        "tipo": Factura.TipoFactura.FE,
        "estado": Factura.Estado.ACEPTADA,
        "estado_pago": Factura.EstadoPago.NO_PAGADA,
        "emisor_nit": "900000001",
        "emisor_razon_social": "SINTEL",
        "receptor_nit": nit,
        "receptor_razon_social": f"Cliente {nit}",
        "cliente_uuid": cliente.uuid if cliente else None,
        "fecha_emision": emision,
        "payment_due_date": date.today() - timedelta(days=due_hace),
        "subtotal": Decimal("1000.00"),
        "total": Decimal("1000.00"),
    }
    datos.update(extra)
    return Factura.objects.create(**datos)


def _cliente(nit):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=nit,
        razon_social=f"Cliente {nit}",
        regimen_tributario="ORDINARIO",
    )


def test_vincula_el_cliente_registrado_despues_y_registra_la_vencida():
    factura = _venta("FV900", "900777001")  # cargada antes de que existiera el cliente
    cliente = _cliente("900777001")

    resultado = SincronizacionCarteraConFacturas.ejecutar()

    factura.refresh_from_db()
    assert factura.cliente_uuid == cliente.uuid
    assert resultado["clientes_vinculados"] == 1
    assert resultado["vencidas_registradas"] == 1
    assert Cartera.objects.filter(factura_uuid=factura.uuid, cliente=cliente).count() == 1


def test_es_idempotente():
    _venta("FV901", "900777002")
    _cliente("900777002")

    SincronizacionCarteraConFacturas.ejecutar()
    segunda = SincronizacionCarteraConFacturas.ejecutar()

    assert segunda["clientes_vinculados"] == 0
    assert segunda["vencidas_registradas"] == 0
    assert Cartera.objects.count() == 1


def test_cliente_inexistente_no_se_crea_y_se_informa():
    _venta("FV902", "900777003")

    resultado = SincronizacionCarteraConFacturas.ejecutar()

    assert not Cliente.objects.filter(numero_documento="900777003").exists()
    assert resultado["omitidas"]["cliente_no_registrado"] == 1
    assert resultado["sin_cliente"][0]["numero"] == "FV902"


def test_notas_credito_y_anuladas_no_se_tocan():
    cliente = _cliente("900777004")
    _venta("NC903", "900777004", cliente=cliente, tipo=Factura.TipoFactura.NC)
    _venta("FV904", "900777004", cliente=cliente, estado=Factura.Estado.ANULADA)

    resultado = SincronizacionCarteraConFacturas.ejecutar()

    assert resultado["revisadas"] == 0
    assert resultado["omitidas"]["nota_credito"] == 1
    assert resultado["omitidas"]["anulada_o_rechazada"] == 1
    assert Cartera.objects.count() == 0


def test_factura_pagada_salda_su_cartera_abierta():
    cliente = _cliente("900777005")
    factura = _venta("FV905", "900777005", cliente=cliente)
    SincronizacionCarteraConFacturas.ejecutar()  # queda registrada por vencida
    assert Cartera.objects.get(factura_uuid=factura.uuid).estado_pago != "PAGADA"

    Factura.objects.filter(pk=factura.pk).update(estado_pago=Factura.EstadoPago.PAGADA)
    resultado = SincronizacionCarteraConFacturas.ejecutar()

    assert resultado["pagos_sincronizados"] == 1
    assert Cartera.objects.get(factura_uuid=factura.uuid).estado_pago == "PAGADA"


def test_endpoint_permisos(api_admin, api_operador, api_visor):
    assert api_admin.post(URL).status_code == 200
    assert api_operador.post(URL).status_code == 200
    assert api_visor.post(URL).status_code == 403
