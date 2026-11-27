"""Plan de Cartera, Fase 7: coherencia KPIs/lista, concurrencia de pagos y casos de la matriz."""

import datetime as dt
import threading
from decimal import Decimal

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.clientes.services.pagos_cartera_service import PagoCarteraService
from apps.facturas.models import Factura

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


def _factura(cliente, numero, vence_en=30, total="1000000.00", **extra):
    hoy = timezone.localdate()
    datos = {
        "numero": numero,
        "prefijo": "F7",
        "consecutivo": 1,
        "tipo": "FE",
        "estado": "ACEPTADA",
        "naturaleza": "VENTA",
        "fecha_emision": timezone.now() - dt.timedelta(days=10),
        "payment_due_date": hoy + dt.timedelta(days=vence_en),
        "emisor_nit": "900777012",
        "emisor_razon_social": "Emisor",
        "receptor_nit": cliente.numero_documento,
        "receptor_razon_social": cliente.razon_social,
        "cliente_uuid": cliente.uuid,
        "subtotal": Decimal(total),
        "impuestos": Decimal("0.00"),
        "total": Decimal(total),
    }
    datos.update(extra)
    return Factura.objects.create(**datos)


def _pagar(api, factura, valor):
    resp = api.post(
        f"{API}registrar-pago/",
        {"aplicaciones": [{"cartera_uuid": str(factura.uuid), "valor": valor}]},
        format="json",
    )
    assert resp.status_code == 201, resp.content


@pytest.mark.django_db
def test_kpis_coinciden_con_la_lista_filtrada(api_admin, api_operador):
    c = _cliente("900700001")
    _factura(c, "F7-K1", vence_en=20)  # pendiente, no vencida
    _factura(c, "F7-K2", vence_en=-5)  # pendiente, vencida
    parcial = _factura(c, "F7-K3", vence_en=-2)  # parcial y vencida
    pagada = _factura(c, "F7-K4", vence_en=-9)
    _pagar(api_admin, parcial, "300000.00")
    _pagar(api_admin, pagada, "1000000.00")
    kpis = api_operador.get(f"{API}kpis/").json()

    def filas(**params):
        return api_operador.get(API, {"page_size": 100, **params}).json()["results"]

    pendientes = filas(pendientes=1)
    vencidas = filas(vencidas=1)
    assert kpis["pendiente_count"] == len(pendientes) == 3
    assert Decimal(str(kpis["pendiente_monto"])) == sum(Decimal(r["saldo"]) for r in pendientes)
    assert kpis["vencidas_count"] == len(vencidas) == 2
    assert Decimal(str(kpis["vencido_monto"])) == sum(Decimal(r["saldo"]) for r in vencidas)
    assert Decimal(str(kpis["pendiente_monto"])) == Decimal("2700000.00")


@pytest.mark.django_db
def test_anuladas_y_notas_credito_no_son_cartera_cobrable(api_operador):
    c = _cliente("900700002")
    _factura(c, "F7-OK")
    _factura(c, "F7-ANU", estado="ANULADA")
    _factura(c, "F7-NC", tipo="NC")
    nums = {r["numero_factura"] for r in api_operador.get(API).json()["results"]}
    assert nums == {"F7-OK"}


@pytest.mark.django_db
def test_pago_de_un_cliente_no_se_aplica_a_factura_de_otro(api_admin):
    a, b = _cliente("900700003"), _cliente("900700004")
    fa, fb = _factura(a, "F7-A"), _factura(b, "F7-B")
    resp = api_admin.post(
        f"{API}registrar-pago/",
        {
            "aplicaciones": [
                {"cartera_uuid": str(fa.uuid), "valor": "1000.00"},
                {"cartera_uuid": str(fb.uuid), "valor": "1000.00"},
            ]
        },
        format="json",
    )
    assert resp.status_code in (400, 422)
    assert PagoCliente.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_dos_pagos_simultaneos_no_sobrepasan_el_saldo():
    cliente = _cliente("900700005")
    factura = _factura(cliente, "F7-CC", total="1000000.00")
    resultados = []
    barrera = threading.Barrier(2)

    def pagar(ref):
        try:
            barrera.wait(timeout=10)
            PagoCarteraService.registrar_pago(
                aplicaciones=[{"cartera_uuid": factura.uuid, "valor": Decimal("700000.00")}],
                referencia=ref,
            )
            resultados.append("ok")
        except ValidationError:
            resultados.append("rechazado")
        except Exception as exc:  # pragma: no cover - cualquier otra cosa es un fallo
            resultados.append(f"error: {exc!r}")
        finally:
            connection.close()

    hilos = [threading.Thread(target=pagar, args=(f"CC-{i}",)) for i in range(2)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=30)
    # El segundo espera el bloqueo, ve el saldo que quedo y solo abona lo que faltaba.
    assert resultados == ["ok", "ok"], resultados
    cartera = Cartera.objects.get(factura_uuid=factura.uuid)
    assert cartera.valor_pagado == Decimal("1000000.00")
    assert cartera.saldo == Decimal("0.00")
    montos = sorted(PagoCliente.objects.filter(cartera=cartera).values_list("monto", flat=True))
    assert montos == [Decimal("300000.00"), Decimal("700000.00")]
