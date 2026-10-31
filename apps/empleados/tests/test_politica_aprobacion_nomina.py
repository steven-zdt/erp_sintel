"""
Regresiones de la auditoria de Empleados (2026-10-27):

- Politica de aprobacion ADMIN/OPERADOR en nomina: lo que envia a revision un OPERADOR espera la
  decision del ADMIN en el Centro de Aprobaciones.
- Rechazar la revision de un periodo es solo del ADMIN y solo desde EN_REVISION.
- El VISOR no ve los datos personales del empleado (documento, contacto, seguridad social).

CORRECCION (hallazgo A7, 2026-10-30): lo que envia a revision un ADMIN YA NO queda aprobado
solo -- el motor generico de aprobaciones (`ApprovalBusinessService.aprobar()`) bloquea de forma
generica cualquier autoaprobacion (`aprobador == solicitante`), decision del usuario para
mantener consistencia con Cotizaciones/Proyectos (que nunca se autoaprobaban). Nomina es el unico
de los 3 dominios con politica de autoaprobacion que de verdad pasaba por ese motor generico
(Requisiciones/Ordenes de Compra llaman directo a la funcion del dominio, sin pasar por
`aprobar()`, y siguen autoaprobando sin cambios). Ver memoria.md (2026-10-30).
"""

import pytest

from apps.approvals.models import SolicitudAprobacion
from apps.empleados.models import Devengo, PeriodoNomina
from apps.empleados.tests.test_reglas_flujo_empleados import (
    BASE,
    PERIODOS,
    _contrato,
    _empleado,
    _nomina,
    resolucion,  # noqa: F401 -- fixture
)

CAMPOS_PERSONALES = ("numero_documento", "email", "telefono", "eps", "afp", "arl")


@pytest.fixture
def periodo_con_nomina(api_admin, resolucion, empresa):  # noqa: F811
    emp = _empleado(api_admin, "9101")
    con = _contrato(api_admin, emp["id"])
    dev = _nomina(api_admin, emp["id"], con["id"])
    periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-03",
        fecha_inicio="2026-03-01",
        fecha_fin="2026-03-31",
        fecha_pago="2026-03-31",
        estado="PRELIQUIDADO",
    )
    Devengo.objects.filter(uuid=dev["uuid"]).update(periodo=periodo)
    return periodo, dev, emp


@pytest.mark.django_db
class TestPoliticaDeAprobacionNomina:
    def test_periodo_enviado_por_admin_ya_no_se_autoaprueba(self, api_admin, periodo_con_nomina):
        periodo, _dev, _emp = periodo_con_nomina

        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/enviar-revision/")

        assert resp.status_code == 200, resp.content
        data = resp.json()
        assert data["estado"] == "EN_REVISION"
        assert data["advertencias"] == [
            "No puede aprobar una solicitud que usted mismo envio a aprobacion."
        ]
        assert SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
            objeto_uuid=periodo.uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        ).exists()

    def test_periodo_enviado_por_admin_lo_aprueba_otro_admin_en_el_centro(
        self, api_admin, periodo_con_nomina
    ):
        from django.contrib.auth import get_user_model

        from apps.approvals.services.business_service import ApprovalBusinessService
        from apps.perfil.services.crud_service import PerfilCRUDService

        periodo, _dev, _emp = periodo_con_nomina
        api_admin.post(f"{PERIODOS}{periodo.uuid}/enviar-revision/")

        solicitud = SolicitudAprobacion.objects.get(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
            objeto_uuid=periodo.uuid,
        )
        otro_usuario = get_user_model().objects.create_user(
            email="otro-admin@sintel.co", password="x-Clave-123", rol="ADMIN", first_name="Otro"
        )
        otro_admin = PerfilCRUDService.perfil_de(otro_usuario)
        ok, resultado, codigo = ApprovalBusinessService.aprobar(str(solicitud.uuid), otro_admin)

        assert ok, resultado
        assert codigo == 200
        periodo.refresh_from_db()
        assert periodo.estado == "APROBADO"

    def test_periodo_enviado_por_operador_espera_al_admin(self, api_operador, periodo_con_nomina):
        periodo, _dev, _emp = periodo_con_nomina

        resp = api_operador.post(f"{PERIODOS}{periodo.uuid}/enviar-revision/")

        assert resp.status_code == 200, resp.content
        assert resp.json()["estado"] == "EN_REVISION"
        assert SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA,
            objeto_uuid=periodo.uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        ).exists()

    def test_nomina_individual_enviada_por_admin_ya_no_se_autoaprueba(
        self, api_admin, periodo_con_nomina
    ):
        _periodo, dev, _emp = periodo_con_nomina

        resp = api_admin.post(f"{BASE}devengos/{dev['uuid']}/enviar-revision/")

        assert resp.status_code == 200, resp.content
        data = resp.json()
        assert data["estado_pago"] == "PENDIENTE"
        assert data["advertencias"] == [
            "No puede aprobar una solicitud que usted mismo envio a aprobacion."
        ]
        assert SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
            objeto_uuid=dev["uuid"],
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        ).exists()


@pytest.mark.django_db
class TestRechazarRevision:
    def test_solo_desde_en_revision(self, api_admin, periodo_con_nomina):
        periodo, _dev, _emp = periodo_con_nomina
        PeriodoNomina.objects.filter(pk=periodo.pk).update(estado="ABIERTO")

        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/rechazar-revision/")

        assert resp.status_code == 400, resp.content
        periodo.refresh_from_db()
        assert periodo.estado == "ABIERTO"

    def test_desde_en_revision_vuelve_a_preliquidado(
        self, api_admin, api_operador, periodo_con_nomina
    ):
        periodo, _dev, _emp = periodo_con_nomina
        assert api_operador.post(f"{PERIODOS}{periodo.uuid}/enviar-revision/").status_code == 200

        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/rechazar-revision/")

        assert resp.status_code == 200, resp.content
        assert resp.json()["estado"] == "PRELIQUIDADO"

    def test_el_operador_no_rechaza_la_revision(self, api_operador, periodo_con_nomina):
        periodo, _dev, _emp = periodo_con_nomina
        assert api_operador.post(f"{PERIODOS}{periodo.uuid}/enviar-revision/").status_code == 200

        resp = api_operador.post(f"{PERIODOS}{periodo.uuid}/rechazar-revision/")

        assert resp.status_code == 403, resp.content
        periodo.refresh_from_db()
        assert periodo.estado == "EN_REVISION"


@pytest.mark.django_db
class TestDatosPersonalesParaVisor:
    def test_listado_y_detalle_no_traen_datos_personales(self, api_admin, api_visor, empresa):
        emp = _empleado(api_admin, "9102")

        listado = api_visor.get(BASE)
        detalle = api_visor.get(f"{BASE}{emp['uuid']}/")

        assert listado.status_code == 200 and detalle.status_code == 200
        fila = listado.json()["results"][0]
        for campo in CAMPOS_PERSONALES:
            assert campo not in fila
            assert campo not in detalle.json()
        assert detalle.json()["primer_nombre"] == "Ana"

    @pytest.mark.parametrize("cliente", ["api_admin", "api_operador"])
    def test_admin_y_operador_si_los_ven(self, request, api_admin, empresa, cliente):
        emp = _empleado(api_admin, "9103")
        api = request.getfixturevalue(cliente)

        detalle = api.get(f"{BASE}{emp['uuid']}/")

        assert detalle.status_code == 200
        assert detalle.json()["numero_documento"] == "9103"
        assert detalle.json()["email"] == "ana9103@example.com"
