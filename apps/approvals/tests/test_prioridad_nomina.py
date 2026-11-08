"""G7-02 / G5-01: la prioridad de un pago de nomina depende de monto y urgencia, y la revision avisa
de pagos posteriores al retiro del colaborador."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.business_service import (
    ApprovalBusinessService,
    _prioridad_nomina,
    devengos_posteriores_al_retiro,
)
from apps.approvals.services.trace_service import ApprovalTraceService
from apps.empleados.models import Contrato, Devengo, Empleado
from apps.perfil.services.crud_service import PerfilCRUDService

pytestmark = pytest.mark.django_db

P = SolicitudAprobacion.Prioridad
T = SolicitudAprobacion.TipoDocumento
HOY = date.today()


@pytest.mark.parametrize(
    "total,dias,retirados,esperada",
    [
        ("1000000", 30, False, P.BAJA),
        ("1000000", 7, False, P.MEDIA),
        ("5000000", 30, False, P.MEDIA),
        ("1000000", 3, False, P.ALTA),
        ("1000000", -5, False, P.ALTA),  # pago vencido
        ("20000000", 30, False, P.ALTA),
        ("1000000", 30, True, P.ALTA),  # le pagaria a un retirado
    ],
)
def test_prioridad_segun_monto_urgencia_y_retiro(total, dias, retirados, esperada):
    assert _prioridad_nomina(Decimal(total), HOY + timedelta(days=dias), retirados) == esperada


@pytest.fixture
def devengo_de_retirado(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1098765432",
        primer_nombre="Rosa",
        primer_apellido="Retirada",
        email="rosa.ret@example.com",
        estado="RETIRADO",
        fecha_ingreso="2024-01-01",
        fecha_retiro="2026-07-01",
        eps="EPS004",
        afp="AFP001",
        arl="ARL002",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio="2024-01-01",
        salario_mensual=Decimal("855000.00"),
        cargo="Auxiliar",
    )
    return Devengo.objects.create(
        empleado=empleado,
        contrato=contrato,
        periodo_mes="2026-07",
        fecha_pago="2026-07-15",
        salario_base=Decimal("855000.00"),
        salud_empleado=Decimal("0.00"),
        pension_empleado=Decimal("0.00"),
        neto_pagar=Decimal("855000.00"),
    )


def test_detecta_devengos_posteriores_al_retiro(devengo_de_retirado):
    filas = devengos_posteriores_al_retiro(Devengo.objects.all())

    assert [(f[0], f[3]) for f in filas] == [("Rosa Retirada", Decimal("855000.00"))]
    # un pago hasta el dia del retiro es legitimo
    Devengo.objects.update(fecha_pago="2026-07-01")
    assert devengos_posteriores_al_retiro(Devengo.objects.all()) == []


def test_la_revision_avisa_y_la_solicitud_nace_con_prioridad_alta(
    devengo_de_retirado, usuario_admin
):
    ok, sol, _ = ApprovalBusinessService.crear_solicitud(
        tipo_documento=T.PAGO_NOMINA_INDIVIDUAL,
        objeto_uuid=devengo_de_retirado.uuid,
        solicitante=PerfilCRUDService.perfil_de(usuario_admin),
    )
    assert ok, sol
    assert sol.prioridad == P.ALTA  # vencido y a un retirado

    alertas = ApprovalTraceService.construir_trazabilidad(sol)["alerts"]

    assert len(alertas) == 1 and alertas[0]["nivel"] == "ROJO"
    assert "Rosa Retirada" in alertas[0]["mensaje"] and "01/07/2026" in alertas[0]["mensaje"]
