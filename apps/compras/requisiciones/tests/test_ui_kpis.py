"""Tarjetas de Requisiciones: una por etapa del ciclo, con las urgentes a la vista."""

import datetime as dt
from decimal import Decimal

import pytest

from apps.compras.models import PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.requisiciones.services.selectors import RequisicionCompraSelector
from apps.empresa.models import Sede
from apps.perfil.services.crud_service import PerfilCRUDService

pytestmark = pytest.mark.django_db

KPIS = "/api/v1/compras/requisiciones/render-kpis/"
HOY = dt.date.today()


@pytest.fixture
def base(usuario_admin):
    sede = Sede.objects.create(nombre="Sede Req KPI")
    plantilla = PlantillaOrdenCompra.objects.create(
        nombre="Plantilla Req KPI",
        tipo_documento="REQUISICION",
        prefijo="R",
        rango_desde=1,
        rango_hasta=999,
        consecutivo_actual=1,
        vigente=True,
    )
    return sede, plantilla, PerfilCRUDService.perfil_de(usuario_admin)


def _req(base, consecutivo, estado, total, prioridad="MEDIA"):
    sede, plantilla, perfil = base
    return RequisicionCompra.objects.create(
        sede=sede,
        plantilla=plantilla,
        numero_documento=f"R-{consecutivo}",
        consecutivo=consecutivo,
        fecha_solicitud=HOY,
        fecha_necesidad=HOY + dt.timedelta(days=7),
        solicitante=perfil,
        tipo="BIEN",
        prioridad=prioridad,
        estado=estado,
        total_estimado=Decimal(total),
    )


def test_get_kpis_agrupa_por_etapa_y_junta_las_de_compra(base):
    _req(base, 1, "BORRADOR", "100000")
    _req(base, 2, "PENDIENTE_APROBACION", "200000", prioridad="URGENTE")
    _req(base, 3, "APROBADA", "300000", prioridad="ALTA")
    _req(base, 4, "EN_PROCESO_COMPRA", "400000")
    _req(base, 5, "PARCIALMENTE_ATENDIDA", "500000")
    _req(base, 6, "ATENDIDA", "600000")
    _req(base, 7, "RECHAZADA", "999999")  # salen del ciclo: sin tarjeta
    _req(base, 8, "CANCELADA", "888888")

    kpis = RequisicionCompraSelector.get_kpis()

    assert kpis["borrador"] == {"n": 1, "monto": Decimal("100000.00")}
    assert kpis["pendiente"]["n"] == 1
    assert kpis["aprobada"] == {"n": 1, "monto": Decimal("300000.00")}
    assert kpis["en_compra"] == {"n": 2, "monto": Decimal("900000.00")}
    assert kpis["parcial_n"] == 1
    assert kpis["atendida"]["n"] == 1
    assert kpis["pendientes_urgentes"] == 1
    assert kpis["aprobadas_urgentes"] == 1


def test_urgente_solo_cuenta_en_las_etapas_que_esperan_una_accion(base):
    _req(base, 1, "ATENDIDA", "100000", prioridad="URGENTE")
    _req(base, 2, "BORRADOR", "100000", prioridad="URGENTE")

    kpis = RequisicionCompraSelector.get_kpis()

    assert kpis["pendientes_urgentes"] == 0
    assert kpis["aprobadas_urgentes"] == 0


def test_render_kpis_muestra_las_tarjetas_y_los_urgentes(api_admin, base):
    _req(base, 1, "PENDIENTE_APROBACION", "250000", prioridad="URGENTE")

    resp = api_admin.get(KPIS)

    assert resp.status_code == 200
    html = resp.content.decode()
    for estado in ("BORRADOR", "PENDIENTE_APROBACION", "APROBADA", "EN_PROCESO_COMPRA", "ATENDIDA"):
        assert f'data-estado="{estado}"' in html
    assert "1 urgente" in html
    assert "$ 250.000" in html


def test_render_kpis_sin_requisiciones_todo_en_cero(api_admin):
    resp = api_admin.get(KPIS)

    assert resp.status_code == 200
    assert "urgente" not in resp.content.decode()
