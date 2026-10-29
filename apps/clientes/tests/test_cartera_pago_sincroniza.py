"""
Una factura de venta registrada como PAGADA sale de Cartera de inmediato: la obligacion que ya tenga
se salda, el listado por defecto (`?pendientes=1`) deja de mostrarla y sigue disponible con el filtro
de pagadas.
"""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest

from apps.clientes.models import Cartera, CarteraNota, Cliente
from apps.clientes.services.business_service import CarteraBusinessService
from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.facturas.services.crud_service import FacturaCRUDService


def _venta(hace_dias, numero="FE-S-1"):
    empresa = Empresa.objects.first()
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900444111",
        razon_social="Cliente sincroniza",
        regimen_tributario="ORDINARIO",
    )
    return Factura.objects.create(
        numero=numero,
        consecutivo=1,
        naturaleza=Factura.Naturaleza.VENTA,
        estado_pago=Factura.EstadoPago.NO_PAGADA,
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision=datetime.combine(date.today() - timedelta(days=hace_dias), time(12), UTC),
        subtotal=Decimal("5000.00"),
        total=Decimal("5000.00"),
    )


@pytest.mark.django_db
def test_pagar_la_factura_salda_su_cartera_y_deja_nota(empresa):
    factura = _venta(hace_dias=50)  # vencida: queda registrada en Cartera
    cartera = CarteraBusinessService.registrar_factura_vencida(factura)
    assert cartera.estado_pago == "SIN_PAGO"

    FacturaCRUDService.actualizar(factura, {"estado_pago": Factura.EstadoPago.PAGADA})

    cartera.refresh_from_db()
    assert cartera.estado_pago == "PAGADA"
    assert cartera.saldo == Decimal("0")
    assert cartera.valor_pagado == Decimal("5000.00")
    assert CarteraNota.objects.filter(cartera=cartera, texto__startswith="Pagada:").count() == 1


@pytest.mark.django_db
def test_pago_parcial_previo_se_completa_y_es_idempotente(empresa):
    factura = _venta(hace_dias=50, numero="FE-S-2")
    cartera = CarteraBusinessService.registrar_factura_vencida(factura)
    CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto=Decimal("2000.00"))

    FacturaCRUDService.actualizar(factura, {"estado_pago": Factura.EstadoPago.PAGADA})
    FacturaCRUDService.actualizar(factura, {"estado_pago": Factura.EstadoPago.PAGADA})

    cartera.refresh_from_db()
    assert (cartera.estado_pago, cartera.valor_pagado) == ("PAGADA", Decimal("5000.00"))
    assert CarteraNota.objects.filter(cartera=cartera, texto__startswith="Pagada:").count() == 1


@pytest.mark.django_db
def test_cambiar_otro_campo_o_estado_no_toca_la_cartera(empresa):
    factura = _venta(hace_dias=50, numero="FE-S-3")
    cartera = CarteraBusinessService.registrar_factura_vencida(factura)

    FacturaCRUDService.actualizar(factura, {"estado_pago": Factura.EstadoPago.PAGO_PARCIAL})

    cartera.refresh_from_db()
    assert cartera.estado_pago == "SIN_PAGO"
    assert Cartera.objects.filter(factura_uuid=factura.uuid).count() == 1


@pytest.mark.django_db
def test_listado_por_defecto_muestra_solo_lo_pendiente(client, admin_user, empresa):
    client.force_login(admin_user)
    pagada_con_cartera = _venta(hace_dias=50, numero="FE-L-1")
    CarteraBusinessService.registrar_factura_vencida(pagada_con_cartera)
    FacturaCRUDService.actualizar(pagada_con_cartera, {"estado_pago": "PAGADA"})
    # Pagada sin fila de Cartera: manda el estado de la factura
    pagada_sin_cartera = _venta_otra(pagada_con_cartera, "FE-L-2", "PAGADA")
    pendiente = _venta_otra(pagada_con_cartera, "FE-L-3", "NO_PAGADA")

    def numeros(query):
        resp = client.get(f"/api/v1/clientes/cartera/{query}")
        assert resp.status_code == 200
        return sorted(r["numero_factura"] for r in resp.json()["results"])

    assert numeros("?pendientes=1") == [pendiente.numero]
    assert numeros("") == ["FE-L-1", "FE-L-2", "FE-L-3"]
    assert numeros("?estado_pago=PAGADA") == ["FE-L-1", pagada_sin_cartera.numero]


def _venta_otra(base, numero, estado):
    return Factura.objects.create(
        numero=numero,
        consecutivo=int(numero.split("-")[-1]),
        naturaleza=Factura.Naturaleza.VENTA,
        estado_pago=estado,
        emisor_nit=base.emisor_nit,
        emisor_razon_social=base.emisor_razon_social,
        receptor_nit=base.receptor_nit,
        receptor_razon_social=base.receptor_razon_social,
        cliente_uuid=base.cliente_uuid,
        fecha_emision=base.fecha_emision,
        subtotal=Decimal("100.00"),
        total=Decimal("100.00"),
    )
