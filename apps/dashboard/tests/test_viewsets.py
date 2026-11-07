"""API del Dashboard (/api/v1/dashboard/) y tareas de snapshot.

Reescritos para el ERP single-tenant (los del CRM usaban TenantAPITestCase,
schema_context y config.urls_tenant)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

URL = "/api/v1/dashboard/"


@pytest.fixture(autouse=True)
def _cache_limpia():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
class TestDashboardAPI:
    def test_requiere_autenticacion(self, empresa):
        resp = APIClient().get(URL)
        assert resp.status_code in (401, 403)

    def test_metricas_consolidadas(self, empresa, api_visor):
        resp = api_visor.get(URL)
        assert resp.status_code == 200
        data = resp.json()
        assert data["empresa_nombre"] == empresa.razon_social
        assert data["empresa_nit"] == empresa.nit
        for widget in (
            "facturas",
            "inventario",
            "empleados",
            "gastos",
            "proveedores",
            "proyectos",
            "clientes",
        ):
            assert widget in data
        assert api_visor.get(f"{URL}metricas/").json()["empresa_nit"] == empresa.nit

    def test_cache_e_invalidacion(self, empresa, api_admin):
        from apps.clientes.models import Cliente

        assert api_admin.get(URL).json()["clientes"]["total_clientes"] == 0
        Cliente.objects.create(
            numero_documento="1",
            razon_social="A",
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            regimen_tributario="ORDINARIO",
        )
        assert api_admin.get(URL).json()["clientes"]["total_clientes"] == 0  # cacheado

        assert api_admin.post(f"{URL}invalidar-cache/").status_code == 200
        assert api_admin.get(URL).json()["clientes"]["total_clientes"] == 1

    def test_invalidar_cache_solo_admin(self, empresa, api_operador):
        assert api_operador.post(f"{URL}invalidar-cache/").status_code == 403

    def test_kpis_por_sede(self, empresa, api_visor):
        from apps.empresa.models import Sede

        Sede.objects.create(nombre="Centro")
        resp = api_visor.get(f"{URL}kpis-por-sede/?fecha_inicio=2026-01-01&fecha_fin=2026-12-31")
        assert resp.status_code == 200
        fila = next(f for f in resp.json() if f["sede_nombre"] == "Centro")
        assert fila["ingresos_total"] == "0.00"
        assert fila["proyectos_activos"] == 0

    def test_sin_empresa_responde_estructura_vacia(self, db, api_visor):
        resp = api_visor.get(URL)
        assert resp.status_code == 200
        assert resp.json()["empresa_nombre"] == "-"


@pytest.mark.django_db
class TestSnapshotTasks:
    def test_snapshot_diario_es_idempotente_por_fecha(self, empresa):
        from apps.clientes.models import Cliente
        from apps.dashboard.models import SnapshotMetricaDiaria
        from apps.dashboard.tasks import crear_snapshot_metricas_diarias
        from apps.inventario.models import Producto

        Producto.objects.create(
            codigo="P1",
            nombre="Cable",
            stock_actual=Decimal("2"),
            stock_minimo=Decimal("5"),
            costo_promedio=Decimal("1000"),
        )
        r1 = crear_snapshot_metricas_diarias.apply().get()
        assert r1["creado"] is True

        Cliente.objects.create(
            numero_documento="1",
            razon_social="A",
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            regimen_tributario="ORDINARIO",
        )
        Producto.objects.create(
            codigo="P2",
            nombre="Router",
            stock_actual=Decimal("1"),
            stock_minimo=Decimal("3"),
            costo_promedio=Decimal("1000"),
        )
        r2 = crear_snapshot_metricas_diarias.apply().get()

        assert r2["creado"] is False
        assert SnapshotMetricaDiaria.objects.count() == 1
        snap = SnapshotMetricaDiaria.objects.get()
        assert snap.fecha == timezone.localdate()
        assert snap.total_productos == 2  # recalculado sin el cache del primer run
        assert snap.productos_bajo_stock == 2

    def test_limpiar_snapshots_antiguos(self, empresa):
        from apps.dashboard.models import SnapshotMetricaDiaria
        from apps.dashboard.tasks import limpiar_snapshots_antiguos

        hoy = timezone.localdate()
        SnapshotMetricaDiaria.objects.create(fecha=hoy - timedelta(days=120))
        SnapshotMetricaDiaria.objects.create(fecha=hoy - timedelta(days=10))

        resultado = limpiar_snapshots_antiguos.apply(kwargs={"dias": 90}).get()

        assert resultado["registros_eliminados"] == 1
        assert list(SnapshotMetricaDiaria.objects.values_list("fecha", flat=True)) == [
            hoy - timedelta(days=10)
        ]

    def test_beat_schedule_registrado(self):
        from django.conf import settings

        beat = settings.CELERY_BEAT_SCHEDULE
        assert beat["dashboard-crear-snapshots-diarios"]["task"] == (
            "apps.dashboard.tasks.crear_snapshot_metricas_diarias"
        )
        assert beat["dashboard-limpiar-snapshots-antiguos"]["kwargs"] == {"dias": 90}


@pytest.mark.django_db
def test_visor_no_recibe_el_total_de_nomina(empresa, api_visor, api_operador):
    """El total de nomina agrega salarios: VISOR recibe None; OPERADOR el valor."""
    visor = api_visor.get(URL).json()["empleados"]
    assert visor["total_nómina_mes"] is None
    cache.clear()
    operador = api_operador.get(URL).json()["empleados"]
    assert operador["total_nómina_mes"] is not None
