"""Auditoria de dashboard (2026-10-28): D1 nominas pendientes por empleados distintos, D2 un
extractor roto no se cachea ni se guarda como snapshot, D3 el mes se calcula en hora local,
D4 validacion de fechas de kpis-por-sede."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from celery.exceptions import Retry
from django.core.cache import cache
from django.utils import timezone

from apps.dashboard.models import SnapshotMetricaDiaria
from apps.dashboard.services.business_service import CACHE_KEY_METRICAS
from apps.dashboard.services.extractores import (
    ClientesExtractor,
    EmpleadosExtractor,
    FacturasExtractor,
)
from apps.dashboard.tasks import crear_snapshot_metricas_diarias

URL = "/api/v1/dashboard/"


@pytest.fixture(autouse=True)
def _sin_cache():
    cache.clear()
    yield
    cache.clear()


def _factura(n, emision):
    from apps.facturas.models import Factura

    return Factura.objects.create(
        numero=f"FV-{n}", consecutivo=n, naturaleza="VENTA", estado="ACEPTADA",
        estado_pago="NO_PAGADA", fecha_emision=emision,
        fecha_vencimiento=(timezone.now() + timedelta(days=30)).date(),
        emisor_nit="900123456", emisor_razon_social="Sintel", receptor_nit="800111222",
        receptor_razon_social="Cliente", subtotal=Decimal("100000"), total=Decimal("100000"),
    )  # fmt: skip


def test_d1_dos_devengos_del_mismo_empleado_no_ocultan_a_otro_sin_nomina(empresa):
    from apps.empleados.models import Contrato, Devengo, Empleado

    mes = timezone.localdate().strftime("%Y-%m")
    pares = []
    for i in (1, 2):
        e = Empleado.objects.create(
            tipo_documento="CC", numero_documento=f"99000{i}", primer_nombre=f"E{i}",
            primer_apellido="D1", email=f"d1{i}@example.com", estado="ACTIVO",
            fecha_ingreso="2024-01-01", eps="EPS004", afp="AFP001", arl="ARL002",
        )  # fmt: skip
        c = Contrato.objects.create(
            empleado=e, tipo="INDEF", fecha_inicio="2024-01-01",
            salario_mensual=Decimal("2000000.00"), cargo="X",
        )  # fmt: skip
        pares.append((e, c))
    e1, c1 = pares[0]
    for dia in ("01", "15"):  # quincenas: dos devengos del mismo empleado
        Devengo.objects.create(
            empleado=e1, contrato=c1, periodo_mes=mes, fecha_pago=f"{mes}-{dia}",
            salario_base=Decimal("1000000.00"), salud_empleado=Decimal("0"),
            pension_empleado=Decimal("0"), neto_pagar=Decimal("1000000.00"),
        )  # fmt: skip
    dto = EmpleadosExtractor.extraer_metricas()
    assert (dto.empleados_activos, dto.nominas_pendientes) == (2, 1)


def test_d2_extractor_roto_no_se_cachea_y_el_snapshot_no_se_guarda(empresa):
    _factura(1, timezone.now())
    with patch(
        "apps.facturas.services.selectors.FacturaSelectors.qs_list",
        side_effect=RuntimeError("fallo simulado"),
    ):
        from apps.dashboard.services.business_service import DashboardBusinessService

        metricas = DashboardBusinessService.obtener_metricas_consolidadas()
        assert metricas.facturas.total_facturas == 0
        assert cache.get(CACHE_KEY_METRICAS) is None
        # la tarea se reprograma (retry) en vez de dar por buenos los ceros
        with pytest.raises(Retry, match="facturas"):
            crear_snapshot_metricas_diarias.apply(throw=True).get()
    assert not SnapshotMetricaDiaria.objects.exists()


def test_d2_con_todo_sano_se_cachea_y_se_guarda_el_snapshot(empresa):
    _factura(1, timezone.now())
    assert crear_snapshot_metricas_diarias.apply().get()["status"] == "success"
    assert SnapshotMetricaDiaria.objects.get().total_facturas == 1


def test_d3_ingresos_del_mes_usa_la_fecha_local(empresa):
    # 31/oct 21:00 en Bogota == 1/nov 02:00 UTC: sigue siendo octubre.
    _factura(1, datetime(2026, 10, 31, 15, 0, tzinfo=UTC))
    with patch("django.utils.timezone.now", return_value=datetime(2026, 11, 1, 2, 0, tzinfo=UTC)):
        dto = FacturasExtractor.extraer_metricas()
    assert dto.ingresos_mes == Decimal("100000.00")


def test_d3_cliente_creado_a_las_22h_locales_del_31_no_es_nuevo_del_mes_siguiente(empresa):
    from apps.clientes.models import Cliente

    c = Cliente.objects.create(
        numero_documento="D3", razon_social="D3", tipo_documento="NIT",
        regimen_tributario="ORDINARIO", tipo_persona="JURIDICA",
    )  # fmt: skip
    Cliente.objects.filter(pk=c.pk).update(created_at=datetime(2026, 11, 1, 3, 0, tzinfo=UTC))
    with patch("django.utils.timezone.now", return_value=datetime(2026, 11, 15, 15, 0, tzinfo=UTC)):
        assert ClientesExtractor.extraer_metricas().nuevos_mes == 0


@pytest.mark.parametrize(
    "query",
    [
        "fecha_inicio=abc",
        "fecha_inicio=2026-13-45",
        "fecha_inicio=2026-02-30",
        "fecha_fin=hoy",
        "fecha_inicio=2026-12-31&fecha_fin=2026-01-01",
    ],
)
def test_d4_kpis_por_sede_rechaza_fechas_invalidas(api_admin, empresa, query):
    assert api_admin.get(f"{URL}kpis-por-sede/?{query}").status_code == 422


@pytest.mark.parametrize(
    "query", ["", "fecha_inicio=", "fecha_inicio=2026-01-01&fecha_fin=2026-12-31"]
)
def test_d4_kpis_por_sede_acepta_filtros_vacios_o_validos(api_admin, empresa, query):
    assert api_admin.get(f"{URL}kpis-por-sede/?{query}").status_code == 200


# D8/D9 (auditoria 2026-10-30): el boton "Actualizar" no invalidaba la cache de backend (ya
# existia el endpoint, solo faltaba el cable del lado de JS -- sin cobertura de pytest, ver
# dashboard_main.js) y total_nómina_mes se sobrescribia a None para VISOR sin declarar
# allow_null=True en el serializer (el esquema OpenAPI prometia un decimal siempre presente).


def test_d9_invalidar_cache_solo_admin(api_admin, api_operador, api_visor, empresa):
    assert api_admin.post(f"{URL}invalidar-cache/").status_code == 200
    assert api_operador.post(f"{URL}invalidar-cache/").status_code == 403
    assert api_visor.post(f"{URL}invalidar-cache/").status_code == 403


def test_d9_total_nomina_mes_es_null_para_visor_y_numero_para_admin(api_admin, api_visor, empresa):
    r_admin = api_admin.get(URL)
    assert r_admin.status_code == 200, r_admin.content
    assert r_admin.json()["empleados"]["total_nómina_mes"] is not None

    r_visor = api_visor.get(URL)
    assert r_visor.status_code == 200, r_visor.content
    assert r_visor.json()["empleados"]["total_nómina_mes"] is None
