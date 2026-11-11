"""Plan de Cartera, Fase 3: lista con 20 filas por pagina, fecha del ultimo pago, orden y filtros."""

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

API = "/api/v1/clientes/cartera/"


def _cliente(doc):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=doc,
        razon_social=f"Cliente {doc}",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura(cliente, numero, dias_emision=10, vence_en=None, total="1000.00"):
    hoy = timezone.localdate()
    return Factura.objects.create(
        numero=numero,
        prefijo="F3",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=timezone.now() - dt.timedelta(days=dias_emision),
        payment_due_date=hoy + dt.timedelta(days=vence_en) if vence_en is not None else None,
        emisor_nit="900777012",
        emisor_razon_social="Emisor",
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _filas(resp):
    assert resp.status_code == 200, resp.content
    data = resp.json()
    return data["results"] if isinstance(data, dict) else data


def test_la_lista_pagina_de_a_20_por_defecto(api_operador):
    cliente = _cliente("900999001")
    for i in range(25):
        _factura(cliente, f"F3-P{i:02d}", vence_en=30)
    data = api_operador.get(API).json()
    assert data["count"] == 25 and len(data["results"]) == 20
    assert data["next"] is not None


def test_fecha_ultimo_pago_sigue_al_pago_vigente(api_operador, api_admin):
    cliente = _cliente("900999002")
    f = _factura(cliente, "F3-U1", vence_en=30)
    fila = _filas(api_operador.get(API))[0]
    assert fila["fecha_ultimo_pago"] is None

    ayer = str(timezone.localdate() - dt.timedelta(days=1))
    api_operador.post(
        f"{API}registrar-pago/",
        {"aplicaciones": [{"cartera_uuid": str(f.uuid), "valor": "300"}], "fecha": ayer},
        format="json",
    )
    api_operador.post(
        f"{API}registrar-pago/",
        {"aplicaciones": [{"cartera_uuid": str(f.uuid), "valor": "200"}]},
        format="json",
    )
    fila = _filas(api_operador.get(API))[0]
    assert fila["fecha_ultimo_pago"] == str(timezone.localdate())
    assert fila["valor_pagado"] == "500.00" and fila["ultimo_pago_aproximado"] is False

    # Reversar el ultimo pago: la fecha vuelve al abono anterior.
    ultimo = PagoCliente.objects.filter(cartera__factura_uuid=f.uuid, monto=200).get()
    api_admin.post(
        f"{API}reversar-pago/",
        {"pago_uuid": str(ultimo.uuid), "motivo": "Error de digitacion"},
        format="json",
    )
    fila = _filas(api_operador.get(API))[0]
    assert fila["fecha_ultimo_pago"] == ayer and fila["valor_pagado"] == "300.00"


def test_un_cobro_historico_marca_la_fecha_como_aproximada(api_operador):
    cliente = _cliente("900999003")
    f = _factura(cliente, "F3-H1", vence_en=30)
    cartera = Cartera.objects.create(
        cliente=cliente,
        numero_factura=f.numero,
        factura_uuid=f.uuid,
        valor_total=f.total,
        fecha_emision=timezone.localdate(),
        fecha_vencimiento=timezone.localdate(),
        valor_pagado=Decimal("1000"),
    )
    PagoCliente.objects.create(
        cartera=cartera,
        fecha=timezone.localdate(),
        monto=Decimal("1000"),
        origen="HISTORICO",
        contabilizar=False,
    )
    fila = _filas(api_operador.get(API))[0]
    assert fila["fecha_ultimo_pago"] and fila["ultimo_pago_aproximado"] is True


def test_filtro_por_cliente_devuelve_solo_sus_facturas(api_operador):
    a, b = _cliente("900999004"), _cliente("900999005")
    _factura(a, "F3-A1", vence_en=30)
    _factura(a, "F3-A2", vence_en=30)
    _factura(b, "F3-B1", vence_en=30)
    filas = _filas(api_operador.get(API, {"cliente_uuid": str(a.uuid)}))
    assert {f["numero_factura"] for f in filas} == {"F3-A1", "F3-A2"}
    por_nit = _filas(api_operador.get(API, {"search": "900999005"}))
    assert [f["numero_factura"] for f in por_nit] == ["F3-B1"]


def test_orden_inicial_vencidas_primero_y_luego_pagadas(api_operador):
    cliente = _cliente("900999006")
    _factura(cliente, "F3-NOVENCE", dias_emision=2, vence_en=20)
    _factura(cliente, "F3-VENCE10", dias_emision=40, vence_en=-10)
    _factura(cliente, "F3-VENCE30", dias_emision=60, vence_en=-30)
    pagada = _factura(cliente, "F3-PAGADA", dias_emision=50, vence_en=-40)
    api_operador.post(
        f"{API}registrar-pago/",
        {"aplicaciones": [{"cartera_uuid": str(pagada.uuid), "valor": "1000"}]},
        format="json",
    )
    orden = [f["numero_factura"] for f in _filas(api_operador.get(API))]
    assert orden == ["F3-VENCE30", "F3-VENCE10", "F3-NOVENCE", "F3-PAGADA"]


def test_orden_explicito_y_rango_de_vencimiento(api_operador):
    cliente = _cliente("900999007")
    _factura(cliente, "F3-R1", vence_en=5, total="500.00")
    _factura(cliente, "F3-R2", vence_en=15, total="900.00")
    por_saldo = _filas(api_operador.get(API, {"ordering": "-saldo"}))
    assert [f["numero_factura"] for f in por_saldo] == ["F3-R2", "F3-R1"]
    hasta = str(timezone.localdate() + dt.timedelta(days=10))
    rango = _filas(api_operador.get(API, {"vence_hasta": hasta}))
    assert [f["numero_factura"] for f in rango] == ["F3-R1"]
    assert api_operador.get(API, {"vence_desde": "no-es-fecha"}).status_code == 400
