"""
Vencimiento de Cartera por el plazo de pago del cliente (`Cliente.dias_credito`): una factura de venta
sin fecha de vencimiento propia vence a los N dias de su emision; se contrasta con hoy, se lista como
vencida con sus dias de atraso y se registra sola en Cartera.
"""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.clientes.models import Cartera, CarteraNota, Cliente
from apps.clientes.services.business_service import CarteraBusinessService
from apps.clientes.services.vencimiento import dias_de_atraso, vencimiento_efectivo
from apps.empresa.models import Empresa
from apps.facturas.models import Factura


def _cliente(dias_credito, doc="900555111"):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=doc,
        razon_social=f"Cliente plazo {doc}",
        regimen_tributario="ORDINARIO",
        dias_credito=dias_credito,
    )


def _factura(cliente, numero, hace_dias, due_date=None, estado=Factura.EstadoPago.NO_PAGADA):
    empresa = Empresa.objects.first()
    emision = datetime.combine(date.today() - timedelta(days=hace_dias), time(12), UTC)
    return Factura.objects.create(
        numero=numero,
        consecutivo=int(numero.split("-")[-1]),
        naturaleza=Factura.Naturaleza.VENTA,
        estado_pago=estado,
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision=emision,
        payment_due_date=due_date,
        subtotal=Decimal("1000.00"),
        total=Decimal("1000.00"),
    )


def test_vencimiento_efectivo_prefiere_la_fecha_de_la_factura():
    emision = datetime(2026, 1, 10, 12, tzinfo=UTC)
    assert vencimiento_efectivo(emision, date(2026, 2, 1), 30) == (date(2026, 2, 1), "FACTURA")
    assert vencimiento_efectivo(emision, None, 30) == (date(2026, 2, 9), "CLIENTE")
    assert vencimiento_efectivo(emision, None, 0) == (date(2026, 1, 10), "CLIENTE")
    assert vencimiento_efectivo(emision, None, None) == (None, None)


def test_dias_de_atraso_no_es_negativo():
    hoy = date(2026, 5, 10)
    assert dias_de_atraso(date(2026, 5, 1), hoy) == 9
    assert dias_de_atraso(date(2026, 5, 10), hoy) == 0
    assert dias_de_atraso(date(2026, 6, 1), hoy) == 0
    assert dias_de_atraso(None, hoy) == 0


@pytest.mark.django_db
def test_listado_calcula_vencimiento_con_el_plazo_del_cliente(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = _cliente(30)
    _factura(cliente, "FE-P-1", hace_dias=45)  # vencio hace 15 dias
    _factura(cliente, "FE-P-2", hace_dias=10)  # vence en 20 dias
    _factura(cliente, "FE-P-3", hace_dias=60, due_date=date.today() + timedelta(days=5))

    resp = client.get("/api/v1/clientes/cartera/")
    assert resp.status_code == 200
    filas = {r["numero_factura"]: r for r in resp.json()["results"]}

    vencida = filas["FE-P-1"]
    assert vencida["vencimiento_origen"] == "CLIENTE"
    assert vencida["fecha_vencimiento"] == str(date.today() - timedelta(days=15))
    assert vencida["dias_atraso"] == 15
    assert vencida["vencida"] is True

    assert filas["FE-P-2"]["vencida"] is False
    assert filas["FE-P-2"]["dias_atraso"] == 0
    # La fecha que declara la factura manda sobre el plazo del cliente
    assert filas["FE-P-3"]["vencimiento_origen"] == "FACTURA"
    assert filas["FE-P-3"]["vencida"] is False


@pytest.mark.django_db
def test_sin_plazo_declarado_no_se_infiere_vencimiento(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = _cliente(None)
    _factura(cliente, "FE-S-1", hace_dias=400)

    fila = client.get("/api/v1/clientes/cartera/").json()["results"][0]
    assert fila["fecha_vencimiento"] is None
    assert fila["vencimiento_origen"] is None
    assert fila["vencida"] is False


@pytest.mark.django_db
def test_filtro_vencidas_y_kpis_usan_el_plazo_del_cliente(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = _cliente(30)
    _factura(cliente, "FE-F-1", hace_dias=45)
    _factura(cliente, "FE-F-2", hace_dias=10)
    _factura(cliente, "FE-F-3", hace_dias=90, estado=Factura.EstadoPago.PAGADA)

    filas = client.get("/api/v1/clientes/cartera/?vencidas=1").json()["results"]
    assert [r["numero_factura"] for r in filas] == ["FE-F-1"]

    kpis = client.get("/api/v1/clientes/cartera/kpis/").json()
    assert kpis["vencidas_count"] == 1
    assert Decimal(kpis["vencido_monto"]) == Decimal("1000.00")


@pytest.mark.django_db
def test_plazo_se_edita_por_api_y_acepta_vacio(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = _cliente(None, doc="900555222")

    resp = client.patch(
        f"/api/v1/clientes/{cliente.uuid}/",
        {"dias_credito": 45},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["dias_credito"] == 45
    cliente.refresh_from_db()
    assert cliente.dias_credito == 45

    resp = client.patch(
        f"/api/v1/clientes/{cliente.uuid}/",
        {"dias_credito": None},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    cliente.refresh_from_db()
    assert cliente.dias_credito is None


@pytest.mark.django_db
def test_registrar_factura_vencida_crea_cartera_con_nota_e_idempotente(empresa):
    cliente = _cliente(30, doc="900555333")
    factura = _factura(cliente, "FE-R-1", hace_dias=50)  # 20 dias de atraso

    cartera = CarteraBusinessService.registrar_factura_vencida(factura)

    assert cartera is not None
    assert cartera.numero_factura == "FE-R-1"
    assert cartera.cliente_id == cliente.id
    assert cartera.fecha_vencimiento == timezone.localdate() - timedelta(days=20)
    assert cartera.valor_total == Decimal("1000.00")
    nota = CarteraNota.objects.get(cartera=cartera)
    assert "20 dias de atraso" in nota.texto
    assert "plazo de 30 dias" in nota.texto

    assert CarteraBusinessService.registrar_factura_vencida(factura) is None
    assert Cartera.objects.filter(factura_uuid=factura.uuid).count() == 1


@pytest.mark.django_db
def test_registrar_factura_vencida_ignora_lo_que_no_aplica(empresa):
    cliente = _cliente(30, doc="900555444")
    vigente = _factura(cliente, "FE-N-1", hace_dias=10)
    pagada = _factura(cliente, "FE-N-2", hace_dias=90, estado=Factura.EstadoPago.PAGADA)
    sin_plazo = _factura(_cliente(None, doc="900555445"), "FE-N-3", hace_dias=90)

    for factura in (vigente, pagada, sin_plazo):
        assert CarteraBusinessService.registrar_factura_vencida(factura) is None
    assert Cartera.objects.count() == 0


@pytest.mark.django_db
def test_registrar_factura_vencida_ignora_notas_credito_y_debito(empresa):
    """
    CAR-002 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): una NC/ND vencida
    (estado_pago=NO_PAGADA por defecto) no debe generar una Cartera -- no es una venta nueva por
    cobrar. Hallazgo real: NC139 en produccion tenia una fila de Cartera por este gap.
    """
    cliente = _cliente(30, doc="900555888")
    nc = _factura(cliente, "NC-R-1", hace_dias=50)
    nc.tipo = Factura.TipoFactura.NC
    nc.save(update_fields=["tipo"])
    nd = _factura(cliente, "ND-R-1", hace_dias=50)
    nd.tipo = Factura.TipoFactura.ND
    nd.save(update_fields=["tipo"])

    for factura in (nc, nd):
        assert CarteraBusinessService.registrar_factura_vencida(factura) is None
    assert Cartera.objects.count() == 0


@pytest.mark.django_db
def test_sincronizacion_diaria_registra_solo_las_vencidas_sin_cartera(empresa):
    cliente = _cliente(15, doc="900555666")
    _factura(cliente, "FE-D-1", hace_dias=40)
    _factura(cliente, "FE-D-2", hace_dias=5)
    ya = _factura(cliente, "FE-D-3", hace_dias=40)
    CarteraBusinessService.registrar_factura_vencida(ya)

    resultado = CarteraBusinessService.sincronizar_facturas_vencidas()

    assert resultado == {"revisadas": 1, "registradas": 1}
    assert sorted(Cartera.objects.values_list("numero_factura", flat=True)) == ["FE-D-1", "FE-D-3"]
    # Segunda corrida: nada nuevo
    assert CarteraBusinessService.sincronizar_facturas_vencidas() == {
        "revisadas": 0,
        "registradas": 0,
    }


@pytest.mark.django_db
def test_plazo_por_defecto_es_30_dias_calendario(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900555777",
        razon_social="Cliente sin plazo explicito",
        regimen_tributario="ORDINARIO",
    )
    assert cliente.dias_credito == 30

    resp = client.post(
        "/api/v1/clientes/",
        {
            "tipo_persona": "NATURAL",
            "tipo_documento": "CC",
            "numero_documento": "1098765432",
            "razon_social": "Persona por API",
            "regimen_tributario": "NO_RESP",
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["dias_credito"] == 30

    # La factura sin vencimiento propio vence a los 30 dias calendario de emitida
    _factura(cliente, "FE-C-1", hace_dias=31)
    fila = client.get("/api/v1/clientes/cartera/").json()["results"][0]
    assert fila["dias_atraso"] == 1
