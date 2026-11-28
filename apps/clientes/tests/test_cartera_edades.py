"""Cartera por edades (plan post-auditoria, Fase 8): saldos a una fecha, por tramos de atraso y por cliente."""

import datetime as dt
from decimal import Decimal as D

import pytest
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.clientes.services.cartera_edades_service import edades
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db
CORTE = dt.date(2026, 6, 30)
URL = "/api/v1/clientes/cartera/edades/"


def _cliente(nit, nombre):
    return Cliente.objects.create(
        tipo_persona="JURIDICA", tipo_documento="NIT", numero_documento=nit, razon_social=nombre
    )


def _factura(cliente, numero, vence, total, pagado=0, emision=dt.date(2026, 1, 2)):
    return Cartera.objects.create(
        cliente=cliente,
        numero_factura=numero,
        fecha_emision=emision,
        fecha_vencimiento=vence,
        valor_total=D(total),
        valor_pagado=D(pagado),
    )


def test_agrupa_por_tramo_y_cliente():
    uno, dos = _cliente("900100100", "Uno"), _cliente("900200200", "Dos")
    _factura(uno, "A-1", CORTE, 100)  # vence el mismo dia: aun no esta vencida
    _factura(uno, "A-2", CORTE - dt.timedelta(days=30), 200)
    _factura(uno, "A-3", CORTE - dt.timedelta(days=91), 300)
    _factura(dos, "B-1", CORTE - dt.timedelta(days=31), 400)
    _factura(dos, "B-2", CORTE, 50, pagado=50)  # pagada: no aparece
    _factura(dos, "B-3", CORTE, 999, emision=CORTE + dt.timedelta(days=1))  # emitida despues

    r = edades(CORTE)

    valores = {t["clave"]: t["valor"] for t in r["tramos"]}
    assert (r["total"], r["vencido"]) == (1000, 900)
    assert valores == {
        "por_vencer": 100,
        "d1_30": 200,
        "d31_60": 400,
        "d61_90": 0,
        "d91_180": 300,
        "d181_360": 0,
        "mas_360": 0,
    }
    assert [(c["nombre"], c["total"], c["porcentaje"]) for c in r["clientes"]] == [
        ("Uno", 600, D("60.00")),
        ("Dos", 400, D("40.00")),
    ]
    assert [d["factura"] for d in r["clientes"][0]["documentos"]] == ["A-1", "A-2", "A-3"]


def test_a_una_fecha_pasada_devuelve_los_cobros_posteriores():
    factura = _factura(_cliente("900300300", "Tres"), "C-1", dt.date(2026, 2, 1), 100, pagado=100)
    for dia, monto in ((5, 30), (20, 45)):
        PagoCliente.objects.create(cartera=factura, fecha=dt.date(2026, 7, dia), monto=D(monto))
    PagoCliente.objects.create(cartera=factura, fecha=dt.date(2026, 3, 1), monto=D(25))

    antes = edades(CORTE)
    assert antes["total"] == 75
    assert antes["clientes"][0]["documentos"][0]["dias"] == (CORTE - dt.date(2026, 2, 1)).days
    assert edades(dt.date(2026, 7, 31))["clientes"] == []


@pytest.mark.parametrize("fecha_factura", [None, dt.date(2026, 4, 1)])
def test_el_vencimiento_es_el_de_la_factura_o_el_plazo_del_cliente(fecha_factura):
    cliente = _cliente("900500500", "Cinco")
    cliente.dias_credito = 45
    cliente.save(update_fields=["dias_credito"])
    factura = Factura.objects.create(
        numero="FV-900",
        consecutivo=900,
        naturaleza=Factura.Naturaleza.VENTA,
        emisor_nit="901000000",
        emisor_razon_social="Empresa",
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision=dt.datetime(2026, 3, 1, 12, tzinfo=dt.UTC),
        payment_due_date=fecha_factura,
        subtotal=D("100"),
        total=D("100"),
    )
    obligacion = _factura(cliente, "E-1", dt.date(2026, 6, 1), 100, emision=dt.date(2026, 3, 1))
    Cartera.objects.filter(pk=obligacion.pk).update(factura_uuid=factura.uuid)

    (documento,) = edades(CORTE)["clientes"][0]["documentos"]

    assert documento["vence"] == (fecha_factura or dt.date(2026, 4, 15))
    assert documento["dias"] == (CORTE - documento["vence"]).days


def test_la_api_entrega_importes_exactos_y_rechaza_fechas_malas(api_visor):
    _factura(_cliente("900400400", "Cuatro"), "D-1", dt.date(2026, 2, 1), "10.25")
    r = api_visor.get(URL, {"corte": "2026-06-30"})
    assert r.status_code == 200
    assert r.json()["total"] == "10.25" and r.json()["corte"] == "2026-06-30"
    assert api_visor.get(URL).status_code == 200
    manana = (timezone.localdate() + dt.timedelta(days=1)).isoformat()
    for mala in (manana, "30/06/2026"):
        assert api_visor.get(URL, {"corte": mala}).status_code in (400, 422), mala
