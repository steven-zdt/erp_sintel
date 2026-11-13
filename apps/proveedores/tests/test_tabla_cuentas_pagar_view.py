"""
Test del endpoint DataTables server-side (manual) de Cuentas por Pagar
(migracion DataTables 3.x, ver docs/remediation/TABLES_FORMS_MIGRATION_STATUS.md).

POST /api/v1/proveedores/cuentas-pagar/dt/ -- CuentasPagarViewSet.dt().
Reemplaza la vieja vista server-rendered `/ui/proveedores/cuentas-pagar/tabla/`
(django-tables2 + HTMX, retirada al migrar).

Verifica:
1. El endpoint responde 200 tras login por sesion y devuelve el contrato
   DataTables {draw, recordsTotal, recordsFiltered, data}.
2. Las facturas de compra (Factura.naturaleza=COMPRA) se listan como filas
   de Cuentas por Pagar, con el mismo mapeo de campos que
   FacturaCxPListSerializer (fuente de verdad, api/serializers.py).
3. El filtro ?estado_pago= (query string, no columna DataTables -- ver
   docstring de dt() en viewsets.py) y la busqueda global (search.value)
   funcionan.

Nota: esta migracion corrigio de paso dos bugs funcionales pre-existentes:
- La grilla Tabulator (`cuentas_pagar_list.js`) nunca se inicializaba: su
  `init()` no era llamado desde ninguna parte (el handler `shown.bs.tab` en
  proveedores_main.js solo hacia un console.log).
- El input de busqueda (#search-cuentas-pagar) enviaba `?search=` a la API,
  pero `CuentasPagarViewSet.list()` nunca leia ese parametro -- se agrego
  soporte real de busqueda en CuentasPagarSelector.qs_list_facturas_compra()
  y en el ViewSet.
"""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone as _tz

from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.perfil.models import Perfil
from apps.proveedores.models import CuentasPagar, Proveedor


def _ahora():
    return _tz.now()


User = get_user_model()

DT_URL = "/api/v1/proveedores/cuentas-pagar/dt/"


def _dt_payload(**overrides):
    payload = {
        "draw": 1,
        "start": 0,
        "length": 10,
        "search": {"value": ""},
        "order": [],
        "columns": [],
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def _admin_con_cxp(empresa):
    empresa = Empresa.objects.only("id").first()
    proveedor = Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="800555666",
        razon_social="Proveedor CxP SAS",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    Factura.objects.create(
        fecha_emision=_ahora(),
        numero="FCOMPRA-001",
        emisor_nit=proveedor.numero_documento,
        emisor_razon_social=proveedor.razon_social,
        receptor_nit=empresa.nit,
        receptor_razon_social=empresa.razon_social,
        naturaleza=Factura.Naturaleza.COMPRA,
        proveedor_uuid=proveedor.uuid,
        subtotal=100000,
        impuestos=19000,
        total=119000,
        estado_pago=Factura.EstadoPago.NO_PAGADA,
    )
    Factura.objects.create(
        fecha_emision=_ahora(),
        numero="FCOMPRA-002",
        emisor_nit=proveedor.numero_documento,
        emisor_razon_social=proveedor.razon_social,
        receptor_nit=empresa.nit,
        receptor_razon_social=empresa.razon_social,
        naturaleza=Factura.Naturaleza.COMPRA,
        proveedor_uuid=proveedor.uuid,
        subtotal=50000,
        impuestos=9500,
        total=59500,
        estado_pago=Factura.EstadoPago.PAGADA,
    )

    admin_user = User.objects.create(
        username="admin_cxp", email="admin_cxp@example.com", rol="ADMIN"
    )
    Perfil.objects.get_or_create(user=admin_user)
    return admin_user


@pytest.mark.django_db
def test_dt_cuentas_pagar_render(client, empresa, _admin_con_cxp):
    client.force_login(_admin_con_cxp)

    r = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )

    assert r.status_code == 200, f"Status inesperado: {r.status_code}: {r.content[:500]}"
    body = r.json()
    assert set(body.keys()) == {"draw", "recordsTotal", "recordsFiltered", "data"}
    numeros = [row["numero_factura"] for row in body["data"]]
    assert "FCOMPRA-001" in numeros
    assert "FCOMPRA-002" not in numeros  # PAGADA: no se lista
    nombres = [row["proveedor_nombre"] for row in body["data"]]
    assert "Proveedor CxP SAS" in nombres
    estados = {row["numero_factura"]: row["estado_pago"] for row in body["data"]}
    assert estados["FCOMPRA-001"] == "SIN_PAGO"
    assert "PAGADA" not in estados.values()


@pytest.mark.django_db
def test_dt_cuentas_pagar_filtro_estado(client, empresa, _admin_con_cxp):
    client.force_login(_admin_con_cxp)

    r = client.post(
        f"{DT_URL}?estado_pago=PAGADA",
        data=_dt_payload(),
        content_type="application/json",
    )

    assert r.status_code == 200
    numeros = [row["numero_factura"] for row in r.json()["data"]]
    # Cuentas por pagar no lista lo ya pagado, ni siquiera filtrando por PAGADA.
    assert "FCOMPRA-002" not in numeros
    assert "FCOMPRA-001" not in numeros


@pytest.mark.django_db
def test_dt_cuentas_pagar_busqueda(client, empresa, _admin_con_cxp):
    client.force_login(_admin_con_cxp)

    r = client.post(
        DT_URL,
        data=_dt_payload(search={"value": "FCOMPRA-001"}),
        content_type="application/json",
    )

    assert r.status_code == 200
    numeros = [row["numero_factura"] for row in r.json()["data"]]
    assert "FCOMPRA-001" in numeros
    assert "FCOMPRA-002" not in numeros


@pytest.fixture
def _admin_con_cxp_sin_factura(empresa):
    """
    Hallazgo real (2026-08-26): CuentasPagar sin factura_uuid (generadas al
    aprobar una Orden de Compra, o creadas a mano) eran invisibles en esta
    tabla porque solo leia Factura.naturaleza='COMPRA'. Este fixture no crea
    ninguna Factura -- solo un CuentasPagar suelto, como quedaria una compra
    real sin factura electronica.
    """
    Empresa.objects.only("id").first()
    proveedor = Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="800777888",
        razon_social="Proveedor Sin Factura SAS",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura="OC-SIN-FACTURA-1",
        fecha_emision="2026-06-01",
        fecha_vencimiento="2026-07-01",
        valor_total=Decimal("11900.00"),
    )

    admin_user = User.objects.create(
        username="admin_cxp_sf", email="admin_cxp_sf@example.com", rol="ADMIN"
    )
    Perfil.objects.get_or_create(user=admin_user)
    return admin_user


@pytest.mark.django_db
def test_dt_cuentas_pagar_incluye_cxp_sin_factura(client, empresa, _admin_con_cxp_sin_factura):
    client.force_login(_admin_con_cxp_sin_factura)

    r = client.post(
        DT_URL,
        data=_dt_payload(),
        content_type="application/json",
    )

    assert r.status_code == 200
    body = r.json()
    numeros = [row["numero_factura"] for row in body["data"]]
    nombres = [row["proveedor_nombre"] for row in body["data"]]
    estados = {row["numero_factura"]: row["estado_pago"] for row in body["data"]}
    assert "OC-SIN-FACTURA-1" in numeros
    assert "Proveedor Sin Factura SAS" in nombres
    assert estados["OC-SIN-FACTURA-1"] == "SIN_PAGO"


@pytest.mark.django_db
def test_dt_cuentas_pagar_trae_y_ordena_por_fecha_de_emision(client, empresa, _admin_con_cxp):
    """La lista muestra «Emitida» (columna 2) y ordena por ella, mezclando facturas y CxP manuales."""
    from datetime import UTC, date, datetime

    proveedor = Proveedor.objects.get(numero_documento="800555666")
    Factura.objects.filter(numero="FCOMPRA-001").update(
        fecha_emision=datetime(2026, 3, 10, 15, tzinfo=UTC)
    )
    CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura="CXP-MANUAL-1",
        fecha_emision=date(2026, 1, 5),
        fecha_vencimiento=date(2026, 2, 5),
        valor_total=Decimal("10000"),
    )
    client.force_login(_admin_con_cxp)
    numeros = {}
    for direccion in ("asc", "desc"):
        r = client.post(
            DT_URL,
            data=_dt_payload(order=[{"column": 2, "dir": direccion}]),
            content_type="application/json",
        )
        assert r.status_code == 200, r.content[:300]
        filas = r.json()["data"]
        assert all(f["fecha_emision"] for f in filas)
        numeros[direccion] = [f["numero_factura"] for f in filas]
    assert numeros["asc"].index("CXP-MANUAL-1") < numeros["asc"].index("FCOMPRA-001")
    assert numeros["desc"] == list(reversed(numeros["asc"]))
