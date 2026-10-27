"""
API del Centro de Aprobaciones (`/api/v1/dashboard/aprobaciones/`): permisos por rol, validaciones y
revalidacion del documento. Tambien cubre la trazabilidad de un devengo individual.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.business_service import ApprovalBusinessService
from apps.approvals.services.trace_service import ApprovalTraceService
from apps.cotizaciones.models import Cotizacion
from apps.empleados.models import Contrato, Devengo, Empleado
from apps.perfil.services.crud_service import PerfilCRUDService

URL = "/api/v1/dashboard/aprobaciones/"
T = SolicitudAprobacion.TipoDocumento
E = SolicitudAprobacion.Estado


@pytest.fixture
def solicitud(db, usuario_operador):
    """Solicitud PENDIENTE de una cotizacion, enviada por un OPERADOR."""
    cotizacion = Cotizacion.objects.create(
        numero_cotizacion="COT-API-APR-1",
        fecha_vencimiento=date.today() + timedelta(days=30),
        total_con_impuestos=Decimal("100000.00"),
    )
    ok, sol, _ = ApprovalBusinessService.crear_solicitud(
        tipo_documento=T.COTIZACION,
        objeto_uuid=cotizacion.uuid,
        solicitante=PerfilCRUDService.perfil_de(usuario_operador),
    )
    assert ok, sol
    return sol, cotizacion


def test_resumen_y_bandeja_solo_para_admin(api_admin, api_operador, api_visor, solicitud):
    assert api_admin.get(f"{URL}resumen/").status_code == 200
    assert (
        api_admin.post(
            f"{URL}dt/", {"draw": 1, "start": 0, "length": 10}, format="json"
        ).status_code
        == 200
    )
    for cliente in (api_operador, api_visor):
        assert cliente.get(f"{URL}resumen/").status_code == 403
        assert cliente.post(f"{URL}dt/", {}, format="json").status_code == 403


def test_no_se_crea_por_api(api_admin):
    r = api_admin.post(URL, {}, format="json")
    assert r.status_code == 405 and r.json()["error"] == "creacion_no_soportada"


def test_aprobar_solo_admin_y_deja_estado_aprobado(api_admin, api_operador, solicitud):
    sol, _ = solicitud
    assert api_operador.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json").status_code == 403
    r = api_admin.post(f"{URL}{sol.uuid}/aprobar/", {"observacion": "ok"}, format="json")
    assert r.status_code == 200
    sol.refresh_from_db()
    assert sol.estado == E.APROBADA


def test_aprobar_con_documento_modificado_da_409(api_admin, solicitud):
    sol, cotizacion = solicitud
    Cotizacion.objects.filter(pk=cotizacion.pk).update(total_con_impuestos=Decimal("250000.00"))
    r = api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json")
    assert r.status_code == 409 and r.json()["error"] == "documento_modificado"
    sol.refresh_from_db()
    assert sol.estado == E.PENDIENTE


def test_devolver_exige_comentario(api_admin, api_operador, solicitud):
    sol, _ = solicitud
    assert (
        api_operador.post(
            f"{URL}{sol.uuid}/devolver-correccion/", {"comentario": "x"}, format="json"
        ).status_code
        == 403
    )
    r = api_admin.post(f"{URL}{sol.uuid}/devolver-correccion/", {}, format="json")
    assert r.status_code == 422 and r.json()["error"] == "comentario_requerido"
    r = api_admin.post(
        f"{URL}{sol.uuid}/devolver-correccion/", {"comentario": "Falta el anexo"}, format="json"
    )
    assert r.status_code == 200
    sol.refresh_from_db()
    assert sol.estado == E.DEVUELTA_CORRECCION and sol.comentario_devolucion == "Falta el anexo"


def test_uuid_mal_formado_no_es_500(api_admin):
    assert api_admin.post(f"{URL}no-es-uuid/aprobar/", {}, format="json").status_code in (400, 404)
    assert api_admin.get(f"{URL}no-es-uuid/trazabilidad/").status_code in (400, 404)


def test_trazabilidad_por_api(api_admin, api_visor, solicitud):
    sol, _ = solicitud
    assert api_visor.get(f"{URL}{sol.uuid}/trazabilidad/").status_code == 403
    r = api_admin.get(f"{URL}{sol.uuid}/trazabilidad/")
    assert r.status_code == 200
    assert r.json()["origin"]["numero"] == "COT-API-APR-1"


# ------------------------------------------------------------------ devengo individual
@pytest.fixture
def devengo(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1234567890",
        primer_nombre="Ana",
        primer_apellido="Perez",
        email="ana.apr@example.com",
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
        cargo="Desarrollador",
    )
    return Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-01",
        fecha_pago="2026-01-20",
        salario_base=Decimal("2000000.00"),
        salud_empleado=Decimal("40000.00"),
        pension_empleado=Decimal("40000.00"),
        neto_pagar=Decimal("1920000.00"),
    )


def test_trazabilidad_de_pago_nomina_individual(devengo, usuario_admin):
    ok, sol, _ = ApprovalBusinessService.crear_solicitud(
        tipo_documento=T.PAGO_NOMINA_INDIVIDUAL,
        objeto_uuid=devengo.uuid,
        solicitante=PerfilCRUDService.perfil_de(usuario_admin),
    )
    assert ok, sol
    dto = ApprovalTraceService.construir_trazabilidad(sol)
    assert dto["origin"]["tipo"] == "PAGO_NOMINA_INDIVIDUAL"
    assert dto["origin"]["valor"] == "1920000.00"
    assert dto["origin"]["numero"].startswith("2026-01")
    assert dto["financial_summary"]["neto_pagar"] == "1920000.00"
    assert dto["alerts"] == []
    # El documento desaparece o se anula: la ruta sigue respondiendo.
    Devengo.objects.filter(pk=devengo.pk).update(anulado=True)
    assert ApprovalTraceService.construir_trazabilidad(sol)["alerts"]
