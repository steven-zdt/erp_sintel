"""Plan de Cartera, Fase 6: estado de cuenta PDF por cliente (mismas cifras que la lista)."""

import datetime as dt
from decimal import Decimal
from io import BytesIO

import pytest
from django.utils import timezone
from pypdf import PdfReader

from apps.clientes.models import Cliente
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

API = "/api/v1/clientes/cartera/"
PDF = f"{API}estado-cuenta/"


def _cliente(doc):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=doc,
        razon_social=f"Cliente {doc}",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura(cliente, numero, dias_emision=10, vence_en=30, total="1000.00"):
    hoy = timezone.localdate()
    return Factura.objects.create(
        numero=numero,
        prefijo="EC",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=timezone.now() - dt.timedelta(days=dias_emision),
        payment_due_date=hoy + dt.timedelta(days=vence_en),
        emisor_nit="900777012",
        emisor_razon_social="Emisor",
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _texto(resp):
    assert resp.status_code == 200, resp.content
    assert resp["Content-Type"] == "application/pdf"
    return "\n".join(p.extract_text() for p in PdfReader(BytesIO(resp.content)).pages)


def test_el_pdf_solo_trae_las_facturas_del_cliente(api_operador):
    a, b = _cliente("900111001"), _cliente("900111002")
    _factura(a, "EC-A1")
    _factura(b, "EC-B1")
    texto = _texto(api_operador.get(PDF, {"cliente_uuid": str(a.uuid)}))
    assert "EC-A1" in texto and "EC-B1" not in texto
    assert a.razon_social in texto and "no es una factura electr" in texto.lower()


def test_totales_y_parcial_coinciden_con_la_lista(api_operador, api_admin):
    cliente = _cliente("900111003")
    f = _factura(cliente, "EC-P1", total="1000000.00")
    _factura(cliente, "EC-P2", total="500000.00")
    resp = api_admin.post(
        f"{API}registrar-pago/",
        {
            "aplicaciones": [{"cartera_uuid": str(f.uuid), "valor": "400000.00"}],
            "fecha": str(timezone.localdate()),
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    lista = api_operador.get(API, {"cliente_uuid": str(cliente.uuid)}).json()["results"]
    saldo_pantalla = sum(Decimal(r["saldo"]) for r in lista)
    assert saldo_pantalla == Decimal("1100000.00")
    texto = _texto(api_operador.get(PDF, {"cliente_uuid": str(cliente.uuid)}))
    assert "1.100.000,00" in texto  # saldo total, igual que la pantalla
    assert "Pago Parcial" in texto and "400.000,00" in texto


def test_pagadas_solo_con_la_opcion_y_corte_de_emision(api_operador):
    cliente = _cliente("900111004")
    _factura(cliente, "EC-V1", dias_emision=60)
    _factura(cliente, "EC-N1", dias_emision=1)
    pagada = _factura(cliente, "EC-PAG", dias_emision=5)
    Factura.objects.filter(pk=pagada.pk).update(estado_pago="PAGADA")
    base = {"cliente_uuid": str(cliente.uuid)}
    sin = _texto(api_operador.get(PDF, base))
    assert "EC-PAG" not in sin and "EC-V1" in sin
    con = _texto(api_operador.get(PDF, {**base, "incluir_pagadas": "1"}))
    assert "EC-PAG" in con
    corte = str(timezone.localdate() - dt.timedelta(days=30))
    cortado = _texto(api_operador.get(PDF, {**base, "corte": corte}))
    assert "EC-V1" in cortado and "EC-N1" not in cortado


def test_validaciones_y_permisos(api_operador, api_visor, client):
    cliente = _cliente("900111005")
    assert api_operador.get(PDF).status_code == 400
    assert api_operador.get(PDF, {"cliente_uuid": "zz"}).status_code == 400
    assert (
        api_operador.get(PDF, {"cliente_uuid": "0" * 8 + "-0000-0000-0000-" + "0" * 12}).status_code
        == 404
    )
    assert (
        api_operador.get(PDF, {"cliente_uuid": str(cliente.uuid), "corte": "zz"}).status_code == 400
    )
    assert api_visor.get(PDF, {"cliente_uuid": str(cliente.uuid)}).status_code == 200
    assert client.get(PDF, {"cliente_uuid": str(cliente.uuid)}).status_code in (401, 403)


def test_pdf_con_muchas_facturas_pagina_y_repite_totales(api_operador):
    cliente = _cliente("900111006")
    for i in range(70):
        _factura(cliente, f"EC-M{i:02d}", vence_en=-(i % 100))
    resp = api_operador.get(PDF, {"cliente_uuid": str(cliente.uuid)})
    texto = _texto(resp)
    assert len(PdfReader(BytesIO(resp.content)).pages) > 1
    assert "EC-M00" in texto and "EC-M69" in texto and "70.000,00" in texto
