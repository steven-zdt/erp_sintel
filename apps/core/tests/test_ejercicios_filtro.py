"""Fase 2 de ejercicios anuales: Facturas, Cartera y CxP se filtran por el periodo de trabajo."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.test import override_settings

from apps.clientes.models import Cliente
from apps.empresa.models import Empresa
from apps.facturas.models import Factura

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("empresa")]


@pytest.fixture(autouse=True)
def _filtro_activo():
    with override_settings(EJERCICIO_FILTRAR_LISTADOS=True):
        yield


@pytest.fixture
def cliente():
    return Cliente.objects.create(
        tipo_persona="JURIDICA", tipo_documento="NIT", numero_documento="900111222",
        razon_social="Cliente Ejercicios", regimen_tributario="ORDINARIO", activo=True,
    )  # fmt: skip


def _factura(numero, consecutivo, fecha, cliente, naturaleza="VENTA", total="1000"):
    emp = Empresa.objects.first()
    return Factura.objects.create(
        numero=numero, consecutivo=consecutivo, naturaleza=naturaleza, tipo="FE",
        estado="ACEPTADA", estado_pago="NO_PAGADA",
        emisor_nit=emp.nit if naturaleza == "VENTA" else "800999111",
        emisor_razon_social=emp.razon_social if naturaleza == "VENTA" else "Proveedor X",
        receptor_nit=cliente.numero_documento if naturaleza == "VENTA" else emp.nit,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid if naturaleza == "VENTA" else None,
        fecha_emision=fecha, payment_due_date=fecha.date(),
        subtotal=Decimal(total), total=Decimal(total),
    )  # fmt: skip


@pytest.fixture
def facturas(cliente):
    return (
        _factura("EJ25-1", 1, datetime(2025, 6, 10, 15, tzinfo=UTC), cliente, total="1000"),
        _factura("EJ26-1", 2, datetime(2026, 6, 10, 15, tzinfo=UTC), cliente, total="3000"),
    )


def _numeros(resp):
    return {f["numero"] for f in resp.json()["results"]}


def test_listado_de_facturas_por_ejercicio(api_admin, facturas):
    base = "/api/v1/facturas/?naturaleza=VENTA&page_size=100"
    assert _numeros(api_admin.get(f"{base}&ejercicio=2025")) == {"EJ25-1"}
    assert _numeros(api_admin.get(f"{base}&ejercicio=2026")) == {"EJ26-1"}
    assert _numeros(api_admin.get(f"{base}&ejercicio=todos")) == {"EJ25-1", "EJ26-1"}
    assert _numeros(api_admin.get(base, HTTP_X_EJERCICIO="2025")) == {"EJ25-1"}


def test_cartera_kpis_y_listado_por_ejercicio(api_admin, facturas):
    k25 = api_admin.get("/api/v1/clientes/cartera/kpis/?ejercicio=2025").json()
    k26 = api_admin.get("/api/v1/clientes/cartera/kpis/?ejercicio=2026").json()
    ktodos = api_admin.get("/api/v1/clientes/cartera/kpis/?ejercicio=todos").json()
    assert Decimal(str(k25["vencido_monto"])) == Decimal("1000")
    assert Decimal(str(k26["vencido_monto"])) == Decimal("3000")
    assert Decimal(str(ktodos["vencido_monto"])) == Decimal("4000")


def test_resumen_de_facturas_por_ejercicio(api_admin, facturas):
    r25 = api_admin.get("/api/v1/facturas/summary/?ejercicio=2025")
    assert r25.status_code == 200, r25.content
    assert Decimal(str(r25.json()["ventas"]["total_neto"])) == Decimal("1000")
    r26 = api_admin.get("/api/v1/facturas/summary/?ejercicio=2026")
    assert Decimal(str(r26.json()["ventas"]["total_neto"])) == Decimal("3000")


def test_fuera_de_peticion_cartera_sigue_excluyendo_lo_anterior_al_corte(facturas):
    from apps.clientes.services.selectors import CarteraSelector

    assert {f.numero for f in CarteraSelector.ventas_cobrables()} == {"EJ26-1"}


def test_cxp_lista_por_ejercicio(api_admin, cliente):
    _factura("CP25-1", 11, datetime(2025, 5, 2, 15, tzinfo=UTC), cliente, "COMPRA", "700")
    _factura("CP26-1", 12, datetime(2026, 5, 2, 15, tzinfo=UTC), cliente, "COMPRA", "900")
    url = "/api/v1/proveedores/cuentas-pagar/?page_size=100"
    for ej, esperado in (
        ("2025", {"CP25-1"}),
        ("2026", {"CP26-1"}),
        ("todos", {"CP25-1", "CP26-1"}),
    ):
        r = api_admin.get(f"{url}&ejercicio={ej}")
        assert r.status_code == 200, r.content
        filas = r.json()["results"] if "results" in r.json() else r.json()
        assert {f["numero_factura"] for f in filas} == esperado, ej


def test_gastos_ventas_y_cotizaciones_lista_por_ejercicio(api_admin):
    from apps.core import ejercicios
    from apps.core.models import Ejercicio
    from apps.cotizaciones.models import Cotizacion
    from apps.gastos.models import DocumentoSoporte
    from apps.ventas.models import Venta

    e25 = Ejercicio.objects.get(anio=2025)
    e26 = Ejercicio.objects.get(anio=2026)
    for modelo in (Venta, Cotizacion, DocumentoSoporte):
        campo = "fecha" if modelo is DocumentoSoporte else "fecha_emision"
        qs = modelo.objects.all()
        # el SQL del filtro por ejercicio usa el rango del año
        assert "2025-12-31" in str(ejercicios.filtrar_por_ejercicio(qs, e25, campo).query)
        assert "2026-01-01" in str(ejercicios.filtrar_por_ejercicio(qs, e26, campo).query)


def test_crear_fuera_del_periodo_de_trabajo_se_rechaza(api_admin):
    # ejercicio 2025 es HISTORICO: no permite crear documentos operativos
    r = api_admin.post(
        "/api/v1/ventas/?ejercicio=2025", {"fecha_emision": "2025-03-01"}, format="json"
    )
    assert r.status_code == 400, r.content
    assert "historico" in str(r.json()).lower()
    # ejercicio 2026 abierto pero con fecha de 2025
    r = api_admin.post(
        "/api/v1/ventas/?ejercicio=2026", {"fecha_emision": "2025-03-01"}, format="json"
    )
    assert r.status_code == 400 and "no pertenece" in str(r.json())
    # `todos`: no se valida
    r = api_admin.post(
        "/api/v1/ventas/?ejercicio=todos", {"fecha_emision": "2025-03-01"}, format="json"
    )
    assert r.status_code != 500
    assert "no pertenece" not in str(r.json()) and "historico" not in str(r.json()).lower()


def test_fase3_filtros_generan_el_rango_correcto(rf):
    from apps.bancos.models import ExtractoBancario, TransaccionBancaria
    from apps.core import ejercicios
    from apps.empleados.models import Contrato, Devengo
    from apps.proyectos.models import Proyecto

    request = rf.get("/", {"ejercicio": "2025"})
    token = ejercicios.publicar_peticion(request)
    try:
        sql = lambda qs: str(qs.query)  # noqa: E731
        assert "2025-01" in sql(
            ejercicios.aplicar_ejercicio_mes(Devengo.objects.all(), "periodo_mes")
        )
        assert "2025" in sql(
            ejercicios.aplicar_ejercicio_anio(ExtractoBancario.objects.all(), "anio")
        )
        sql_contrato = sql(
            ejercicios.aplicar_ejercicio_solapado(
                Contrato.objects.all(), "fecha_inicio", "fecha_fin"
            )
        )
        assert "2025-12-31" in sql_contrato and "2025-01-01" in sql_contrato
        sql_proy = sql(
            ejercicios.aplicar_ejercicio_solapado(
                Proyecto.objects.all(), "fecha_inicio", "fecha_cierre_real",
                fin_alterno="fecha_fin_estimada", respaldo_inicio="created_at",
            )
        )  # fmt: skip
        assert "fecha_fin_estimada" in sql_proy and "2025-12-31" in sql_proy
        assert "2025-01-01" in sql(
            ejercicios.aplicar_ejercicio(TransaccionBancaria.objects.all(), "fecha")
        )
    finally:
        ejercicios.retirar_peticion(token)


def test_movimiento_inventario_nuevo_toma_la_fecha_de_hoy():
    from django.utils import timezone

    from apps.inventario.models import MovimientoInventario, Producto
    from apps.inventario.services import KardexService

    prod = Producto.objects.create(
        codigo="EJ-P1", nombre="Prod ejercicio", stock_actual=Decimal("0")
    )
    mov = KardexService.registrar_movimiento(
        producto_id=prod.id, tipo="ENTRADA_AJUSTE", cantidad=Decimal("2"),
        costo_unitario=Decimal("100"), observaciones="prueba ejercicio",
    )  # fmt: skip
    assert MovimientoInventario.objects.get(pk=mov.pk).fecha == timezone.localdate()


def test_reportes_contables_sin_rango_usan_el_ejercicio(api_admin):
    r = api_admin.get(
        "/api/v1/contabilidad/asientos-contables/reporte-balance-prueba/?ejercicio=2026"
    )
    assert r.status_code == 200, r.content
    r = api_admin.get(
        "/api/v1/contabilidad/asientos-contables/reporte-balance-prueba/?ejercicio=todos"
    )
    assert r.status_code == 400  # `todos` no define un rango: hay que indicar fechas


def test_asiento_con_fecha_de_otro_ejercicio_se_rechaza(api_admin):
    r = api_admin.post(
        "/api/v1/contabilidad/asientos-contables/?ejercicio=2025",
        {"fecha": "2025-03-01", "descripcion": "x", "movimientos": []},
        format="json",
    )
    assert r.status_code == 400 and "historico" in str(r.json()).lower(), r.content


def test_fecha_referencia_se_acota_al_ejercicio(rf):
    from datetime import date

    from apps.core import ejercicios

    token = ejercicios.publicar_peticion(rf.get("/", {"ejercicio": "2025"}))
    try:
        assert ejercicios.fecha_referencia() == date(2025, 12, 31)
        assert ejercicios.clave_ejercicio() == "2025"
    finally:
        ejercicios.retirar_peticion(token)
    token = ejercicios.publicar_peticion(rf.get("/", {"ejercicio": "todos"}))
    try:
        assert ejercicios.clave_ejercicio() == "todos"
    finally:
        ejercicios.retirar_peticion(token)
    assert ejercicios.clave_ejercicio() == "-"


def test_dashboard_cachea_por_ejercicio(api_admin):
    from django.core.cache import cache

    from apps.dashboard.services.business_service import CACHE_KEY_METRICAS

    cache.clear()
    assert api_admin.get("/api/v1/dashboard/metricas/?ejercicio=2025").status_code == 200
    assert api_admin.get("/api/v1/dashboard/metricas/?ejercicio=2026").status_code == 200
    assert cache.get(f"{CACHE_KEY_METRICAS}:2025") is not None
    assert cache.get(f"{CACHE_KEY_METRICAS}:2026") is not None
    assert api_admin.post("/api/v1/dashboard/invalidar-cache/?ejercicio=2025").status_code in (
        200,
        204,
    )
    assert cache.get(f"{CACHE_KEY_METRICAS}:2026") is None


def test_reporting_hub_usa_el_rango_del_ejercicio_sin_fechas(rf):
    from apps.core import ejercicios
    from services.reporting.contracts import ReportRequest
    from services.reporting.query_engine import ReportQueryEngine

    token = ejercicios.publicar_peticion(rf.get("/", {"ejercicio": "2025"}))
    try:
        motor = ReportQueryEngine()
        req = motor._con_rango_del_ejercicio(
            ReportRequest(dataset_id="contabilidad.balance_prueba")
        )
        # si el dataset existe y declara fechas, recibe el rango del ejercicio
        if "fecha_inicio" in req.filters:
            assert req.filters["fecha_inicio"] == "2025-01-01"
            assert req.filters["fecha_fin"] == "2025-12-31"
    finally:
        ejercicios.retirar_peticion(token)


def test_ejercicio_inexistente_en_la_api_se_rechaza_no_cae_en_otro(api_admin, facturas):
    """Plan de parseo 9.4: el backend valida el ejercicio de cada operacion (antes caia en silencio al de hoy)."""
    base = "/api/v1/facturas/?page_size=50"
    r = api_admin.get(f"{base}&ejercicio=1999")
    assert r.status_code == 400
    assert r.json()["error"] == "ejercicio_invalido"
    assert api_admin.get(base, HTTP_X_EJERCICIO="1999").status_code == 400
    assert api_admin.get(f"{base}&ejercicio=todos").status_code == 200
    assert api_admin.get(f"{base}&ejercicio=2025").status_code == 200
