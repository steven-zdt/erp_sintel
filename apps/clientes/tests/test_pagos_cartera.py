"""Plan de Cartera, Fase 1: pagos confirmados, aplicacion a varias facturas, reverso que libera."""

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente, PagoCliente
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

API = "/api/v1/clientes/cartera/"


def _cliente(doc="900888001"):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=doc,
        razon_social=f"Cliente {doc}",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura(numero, total="1000.00", estado="ACEPTADA"):
    return Factura.objects.create(
        numero=numero,
        prefijo="PGC",
        consecutivo=1,
        tipo="FE",
        estado=estado,
        naturaleza="VENTA",
        fecha_emision=timezone.now() - dt.timedelta(days=10),
        emisor_nit="900777012",
        emisor_razon_social="Emisor",
        receptor_nit="800777012",
        receptor_razon_social="Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _cartera(cliente, factura):
    hoy = timezone.localdate()
    return Cartera.objects.create(
        cliente=cliente,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        valor_total=factura.total,
        fecha_emision=hoy - dt.timedelta(days=10),
        fecha_vencimiento=hoy,
    )


def _pagar(api, aplicaciones, **extra):
    return api.post(
        f"{API}registrar-pago/",
        {"aplicaciones": aplicaciones, **extra},
        format="json",
    )


def test_pago_parcial_deja_saldo_y_proyecta_en_la_factura(api_operador):
    cliente = _cliente()
    f = _factura("PGC-1")
    c = _cartera(cliente, f)
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "400"}], medio="PSE")
    assert resp.status_code == 201, resp.content
    c.refresh_from_db()
    f.refresh_from_db()
    assert c.valor_pagado == Decimal("400.00") and c.estado_pago == "PARCIAL"
    assert f.valor_pagado == Decimal("400.00") and f.estado_pago == "PAGO_PARCIAL"
    pago = PagoCliente.objects.get(cartera=c)
    assert pago.estado == "CONFIRMADO" and pago.confirmado_por is not None
    assert pago.valor_recibido == Decimal("400.00")


def test_acepta_el_uuid_de_la_factura_sin_cartera(api_operador):
    cliente = _cliente()
    f = _factura("PGC-2")
    f.cliente_uuid = cliente.uuid
    f.save(update_fields=["cliente_uuid"])
    resp = _pagar(api_operador, [{"cartera_uuid": str(f.uuid), "valor": "1000"}])
    assert resp.status_code == 201, resp.content
    f.refresh_from_db()
    assert f.estado_pago == "PAGADA"


def test_un_pago_se_distribuye_entre_facturas_y_comparte_grupo(api_operador):
    cliente = _cliente()
    c1 = _cartera(cliente, _factura("PGC-3"))
    c2 = _cartera(cliente, _factura("PGC-4"))
    resp = _pagar(
        api_operador,
        [
            {"cartera_uuid": str(c1.uuid), "valor": "1000"},
            {"cartera_uuid": str(c2.uuid), "valor": "250"},
        ],
        valor_recibido="1250",
    )
    assert resp.status_code == 201, resp.content
    filas = PagoCliente.objects.filter(cartera__in=[c1, c2])
    assert filas.count() == 2
    assert filas.values("grupo").distinct().count() == 1


def test_total_recibido_distinto_de_las_aplicaciones_se_rechaza(api_operador):
    c = _cartera(_cliente(), _factura("PGC-5"))
    resp = _pagar(
        api_operador, [{"cartera_uuid": str(c.uuid), "valor": "500"}], valor_recibido="900"
    )
    assert resp.status_code == 400
    assert not PagoCliente.objects.exists()


@pytest.mark.parametrize("recibido", ["1500.00", "1000.51", "999.80", "999.01"])
def test_excedente_o_centavos_de_menos_cierran_la_factura(api_operador, recibido):
    f = _factura("PGC-6")
    c = _cartera(_cliente(), f)
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": recibido}])
    assert resp.status_code == 201, resp.content
    c.refresh_from_db()
    f.refresh_from_db()
    assert (c.saldo, c.estado_pago) == (Decimal("0.00"), "PAGADA")
    assert f.valor_pagado == Decimal("1000.00") and f.estado_pago == "PAGADA"
    pago = PagoCliente.objects.get(cartera=c)
    assert pago.monto == Decimal("1000.00") and pago.valor_recibido == Decimal(recibido)
    assert pago.observaciones.startswith(f"Recibido {recibido}, abonado el saldo 1000.00.")


def test_si_falta_un_peso_o_mas_queda_saldo(api_operador):
    c = _cartera(_cliente(), _factura("PGC-6B"))
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "999"}])
    assert resp.status_code == 201, resp.content
    c.refresh_from_db()
    assert (c.saldo, c.estado_pago) == (Decimal("1.00"), "PARCIAL")
    assert PagoCliente.objects.get(cartera=c).observaciones == ""


def test_un_soporte_repartido_en_varias_facturas_las_cierra_y_conserva_lo_recibido(api_operador):
    cliente = _cliente()
    c1 = _cartera(cliente, _factura("PGC-6C", total="5057867.00"))
    c2 = _cartera(cliente, _factura("PGC-6D", total="457132.49"))
    resp = _pagar(
        api_operador,
        [
            {"cartera_uuid": str(c1.uuid), "valor": "5057866.80"},
            {"cartera_uuid": str(c2.uuid), "valor": "457133.00"},
        ],
        valor_recibido="5514999.80",
    )
    assert resp.status_code == 201, resp.content
    filas = PagoCliente.objects.filter(cartera__in=[c1, c2])
    assert sorted(p.monto for p in filas) == [Decimal("457132.49"), Decimal("5057867.00")]
    assert {p.valor_recibido for p in filas} == {Decimal("5514999.80")}
    assert not Cartera.objects.filter(pk__in=[c1.pk, c2.pk], saldo__gt=0).exists()


def test_el_tope_es_el_saldo_neto_de_retenciones(api_operador):
    from apps.contabilidad.models import Retencion

    f = _factura("PGC-6E")
    Retencion.objects.create(
        tipo="RETEFUENTE",
        porcentaje=Decimal("2.50"),
        base=Decimal("1000"),
        monto=Decimal("25.00"),
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=f.pk,
        naturaleza="VENTA",
    )
    c = _cartera(_cliente(), f)
    assert c.saldo == Decimal("975.00")
    # Entre el saldo de Cartera y el de la factura: antes el servidor lo aceptaba completo.
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "990"}])
    assert resp.status_code == 201, resp.content
    c.refresh_from_db()
    assert c.valor_pagado == Decimal("975.00") and c.estado_pago == "PAGADA"
    assert PagoCliente.objects.get(cartera=c).monto == Decimal("975.00")


def test_una_factura_pagada_no_admite_otro_cobro(api_operador):
    c = _cartera(_cliente(), _factura("PGC-6F"))
    assert _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "1000"}]).status_code == 201
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "1000"}])
    assert resp.status_code == 400
    assert PagoCliente.objects.filter(cartera=c).count() == 1


def test_facturas_de_clientes_distintos_se_rechazan(api_operador):
    c1 = _cartera(_cliente("900888010"), _factura("PGC-7"))
    c2 = _cartera(_cliente("900888011"), _factura("PGC-8"))
    resp = _pagar(
        api_operador,
        [
            {"cartera_uuid": str(c1.uuid), "valor": "100"},
            {"cartera_uuid": str(c2.uuid), "valor": "100"},
        ],
    )
    assert resp.status_code == 400
    assert not PagoCliente.objects.exists()


def test_factura_anulada_no_es_cobrable(api_operador):
    c = _cartera(_cliente(), _factura("PGC-9", estado="ANULADA"))
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "100"}])
    assert resp.status_code == 400


def test_fecha_futura_se_rechaza(api_operador):
    c = _cartera(_cliente(), _factura("PGC-10"))
    manana = str(timezone.localdate() + dt.timedelta(days=1))
    resp = _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "100"}], fecha=manana)
    assert resp.status_code == 400


def test_referencia_repetida_del_mismo_cliente_no_duplica_el_pago(api_operador):
    cliente = _cliente()
    c1 = _cartera(cliente, _factura("PGC-11"))
    c2 = _cartera(cliente, _factura("PGC-12"))
    datos = {"medio": "TRANSFERENCIA", "referencia": "TRX-1"}
    assert (
        _pagar(api_operador, [{"cartera_uuid": str(c1.uuid), "valor": "100"}], **datos).status_code
        == 201
    )
    resp = _pagar(api_operador, [{"cartera_uuid": str(c2.uuid), "valor": "100"}], **datos)
    assert resp.status_code == 400
    assert PagoCliente.objects.count() == 1


def test_visor_no_registra_ni_reversa(api_visor):
    c = _cartera(_cliente(), _factura("PGC-13"))
    assert _pagar(api_visor, [{"cartera_uuid": str(c.uuid), "valor": "100"}]).status_code == 403
    resp = api_visor.post(
        f"{API}reversar-pago/",
        {"pago_uuid": "00000000-0000-0000-0000-000000000000", "motivo": "x"},
        format="json",
    )
    assert resp.status_code == 403


def test_reverso_libera_la_factura_y_deja_rastro(api_operador, api_admin):
    cliente = _cliente()
    f = _factura("PGC-14")
    c = _cartera(cliente, f)
    _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "1000"}])
    pago = PagoCliente.objects.get(cartera=c)
    f.refresh_from_db()
    assert f.estado_pago == "PAGADA"

    # El OPERADOR no puede reversar; el ADMIN si, y con motivo.
    datos = {"pago_uuid": str(pago.uuid), "motivo": "Pago devuelto por el banco"}
    assert api_operador.post(f"{API}reversar-pago/", datos, format="json").status_code == 403
    sin_motivo = {"pago_uuid": str(pago.uuid), "motivo": ""}
    assert api_admin.post(f"{API}reversar-pago/", sin_motivo, format="json").status_code == 400
    resp = api_admin.post(f"{API}reversar-pago/", datos, format="json")
    assert resp.status_code == 200, resp.content

    c.refresh_from_db()
    f.refresh_from_db()
    pago.refresh_from_db()
    assert c.valor_pagado == 0 and c.estado_pago == "SIN_PAGO"
    assert f.valor_pagado == 0 and f.estado_pago == "NO_PAGADA"
    assert pago.estado == "REVERSADO"
    reverso = PagoCliente.objects.get(reversa_de=pago)
    assert reverso.monto == Decimal("-1000.00") and reverso.motivo_reverso

    # No se reversa dos veces, y la factura vuelve a poder pagarse.
    assert api_admin.post(f"{API}reversar-pago/", datos, format="json").status_code == 400
    assert _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "1000"}]).status_code == 201


def test_historial_por_uuid_de_cartera_y_de_factura(api_operador):
    f = _factura("PGC-15")
    c = _cartera(_cliente(), f)
    _pagar(api_operador, [{"cartera_uuid": str(c.uuid), "valor": "300"}])
    for uuid in (c.uuid, f.uuid):
        resp = api_operador.get(f"{API}{uuid}/historial-pagos/")
        assert resp.status_code == 200
        assert len(resp.json()) == 1 and resp.json()[0]["monto"] == "300.00"
