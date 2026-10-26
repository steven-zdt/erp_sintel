"""VISOR no ve salarios ni nomina; OPERADOR consulta; ADMIN todo."""

from decimal import Decimal

import pytest

from apps.empleados.models import Contrato, Devengo, Empleado

BASE = "/api/v1/empleados/"


@pytest.fixture
def datos(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1020304050",
        primer_nombre="Luis",
        primer_apellido="Mora",
        email="luis@vis.test",
        estado="ACTIVO",
        fecha_ingreso="2024-01-01",
        eps="EPS004",
        afp="AFP001",
        arl="ARL002",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio="2024-01-01",
        salario_mensual=Decimal("2000000.00"),
        cargo="Dev",
    )
    devengo = Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-01",
        fecha_pago="2026-01-20",
        salario_base=Decimal("2000000.00"),
        salud_empleado=Decimal("80000.00"),
        pension_empleado=Decimal("80000.00"),
        neto_pagar=Decimal("1980000.00"),
    )
    return empleado, contrato, devengo


@pytest.mark.parametrize(
    "ruta",
    ["contratos/", "devengos/", "liquidaciones-prestaciones/", "periodos-nomina/", "summary/"],
)
def test_visor_no_lista_nomina(api_visor, ruta):
    assert api_visor.get(BASE + ruta).status_code == 403


def test_visor_no_ve_detalle_de_contrato_ni_devengo(api_visor, datos):
    _, contrato, devengo = datos
    assert api_visor.get(f"{BASE}contratos/{contrato.uuid}/").status_code == 403
    assert api_visor.get(f"{BASE}devengos/{devengo.uuid}/").status_code == 403
    assert api_visor.get(f"{BASE}devengos/{devengo.uuid}/pdf/").status_code == 403


def test_visor_ve_empleado_pero_sin_contratos(api_visor, api_admin, datos):
    empleado, _, _ = datos
    visor = api_visor.get(f"{BASE}{empleado.uuid}/")
    assert visor.status_code == 200
    assert "contratos" not in visor.json()
    admin = api_admin.get(f"{BASE}{empleado.uuid}/")
    assert admin.json()["contratos"][0]["salario_mensual"]


def test_operador_consulta_pero_no_escribe(api_operador, datos):
    _, contrato, devengo = datos
    assert api_operador.get(BASE + "contratos/").status_code == 200
    assert api_operador.get(f"{BASE}devengos/{devengo.uuid}/").status_code == 200
    assert (
        api_operador.patch(f"{BASE}contratos/{contrato.uuid}/", {"cargo": "X"}).status_code == 403
    )


def test_admin_consulta_todo(api_admin):
    for ruta in ("contratos/", "devengos/", "liquidaciones-prestaciones/", "periodos-nomina/"):
        assert api_admin.get(BASE + ruta).status_code == 200


def test_contrato_inexistente_es_404_y_no_oculta_otros_errores(api_admin):
    import uuid

    r = api_admin.get(f"{BASE}contratos/{uuid.uuid4()}/render-offcanvas/detalle/")
    assert r.status_code == 404


def test_workspace_oculta_pestanas_de_nomina_a_visor(client, usuario_visor, usuario_admin):
    client.force_login(usuario_visor)
    visor = client.get("/").content.decode()
    client.force_login(usuario_admin)
    admin = client.get("/").content.decode()
    for panel in (
        "tab-pane-contratos",
        "tab-pane-periodos",
        "tab-pane-nominas",
        "tab-pane-liquidaciones",
    ):
        assert panel in admin
        assert panel not in visor
    assert "panel-resumen-empleados" in admin
    assert "panel-resumen-empleados" not in visor
    assert "tab-pane-empleados" in visor
