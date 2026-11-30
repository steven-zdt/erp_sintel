"""N5 (auditoria approvals 2026-10-28): anular o eliminar un devengo, o anular un periodo, cierra su
solicitud del Centro de Aprobaciones en vez de dejarla PENDIENTE (contada en el banner)."""

from decimal import Decimal

import pytest

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.business_service import ApprovalBusinessService
from apps.core.eliminacion import eliminar_en_cascada
from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina
from apps.empleados.services.business_service import (
    DevengoBusinessService,
    PeriodoNominaBusinessService,
)
from apps.perfil.services.crud_service import PerfilCRUDService

T = SolicitudAprobacion.TipoDocumento
E = SolicitudAprobacion.Estado


@pytest.fixture
def en_revision(db, usuario_operador):
    """Periodo EN_REVISION con un devengo; ambos con su solicitud PENDIENTE."""
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1234500001",
        primer_nombre="Ana",
        primer_apellido="N5",
        email="ana.n5@example.com",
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
    periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-02",
        fecha_inicio="2026-02-01",
        fecha_fin="2026-02-28",
        fecha_pago="2026-02-28",
        estado="EN_REVISION",
    )
    devengo = Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo=periodo,
        periodo_mes="2026-02",
        fecha_pago="2026-02-28",
        salario_base=Decimal("2000000.00"),
        salud_empleado=Decimal("40000.00"),
        pension_empleado=Decimal("40000.00"),
        neto_pagar=Decimal("1920000.00"),
    )
    perfil = PerfilCRUDService.perfil_de(usuario_operador)
    for tipo, uuid in ((T.PAGO_NOMINA_INDIVIDUAL, devengo.uuid), (T.PAGO_NOMINA, periodo.uuid)):
        ok, sol, _ = ApprovalBusinessService.crear_solicitud(
            tipo_documento=tipo, objeto_uuid=uuid, solicitante=perfil
        )
        assert ok, sol
    return devengo, periodo


def _estado(objeto_uuid):
    return SolicitudAprobacion.objects.get(objeto_uuid=objeto_uuid).estado


def test_anular_devengo_cierra_su_solicitud(en_revision):
    devengo, periodo = en_revision
    DevengoBusinessService.anular_devengo(devengo)
    assert _estado(devengo.uuid) == E.CANCELADA
    assert _estado(periodo.uuid) == E.PENDIENTE  # la del periodo no se toca


def test_eliminar_devengo_cierra_su_solicitud(en_revision):
    devengo, periodo = en_revision
    uuid = devengo.uuid
    eliminar_en_cascada(devengo)
    assert not Devengo.objects.filter(uuid=uuid).exists()
    assert _estado(uuid) == E.CANCELADA
    assert _estado(periodo.uuid) == E.PENDIENTE


def test_anular_periodo_cierra_la_del_periodo_y_las_de_sus_devengos(en_revision):
    devengo, periodo = en_revision
    PeriodoNominaBusinessService.anular_periodo(periodo)
    periodo.refresh_from_db()
    assert periodo.estado == "ANULADO"
    assert _estado(periodo.uuid) == E.CANCELADA
    assert _estado(devengo.uuid) == E.CANCELADA


def test_el_banner_deja_de_contar_lo_anulado(en_revision, api_admin):
    devengo, periodo = en_revision
    assert api_admin.get("/api/v1/dashboard/aprobaciones/resumen/").json()["pendientes"] == 2
    PeriodoNominaBusinessService.anular_periodo(periodo)
    assert api_admin.get("/api/v1/dashboard/aprobaciones/resumen/").json()["pendientes"] == 0
