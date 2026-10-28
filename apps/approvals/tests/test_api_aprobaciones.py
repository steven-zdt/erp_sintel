"""
API del Centro de Aprobaciones (`/api/v1/dashboard/aprobaciones/`): permisos por rol, validaciones y
revalidacion del documento. Tambien cubre la trazabilidad de un devengo individual.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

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


# ------------------------------------------------------------------ auditoria 2026-10-28 (N1-N4)
def _otra_solicitud(n, operador):
    cotizacion = Cotizacion.objects.create(
        numero_cotizacion=f"COT-API-APR-X{n}",
        fecha_vencimiento=date.today() + timedelta(days=30),
        total_con_impuestos=Decimal("100000.00"),
    )
    ok, sol, _ = ApprovalBusinessService.crear_solicitud(
        tipo_documento=T.COTIZACION,
        objeto_uuid=cotizacion.uuid,
        solicitante=PerfilCRUDService.perfil_de(operador),
    )
    assert ok, sol
    return sol, cotizacion


def _dt_con_filtro_de_estado(api, valor):
    """Lo que manda DataTables: el filtro de la columna 9 (Estado) viaja en columns[9].search.value."""
    columnas = [{"data": i, "search": {"value": ""}} for i in range(11)]
    columnas[9]["search"]["value"] = valor
    return api.post(
        f"{URL}dt/", {"draw": 1, "start": 0, "length": 50, "columns": columnas}, format="json"
    )


def test_n1_filtro_inicial_de_estado_deja_solo_pendientes(
    api_admin, solicitud, usuario_operador, usuario_admin
):
    """La tabla nace con 'Pendientes' (searchCols del JS): no debe mezclar estados."""
    pendiente, _ = solicitud
    otra, _ = _otra_solicitud(1, usuario_operador)
    ApprovalBusinessService.aprobar(str(otra.uuid), PerfilCRUDService.perfil_de(usuario_admin))

    solo_pendientes = _dt_con_filtro_de_estado(api_admin, "PENDIENTE").json()["data"]
    assert {f["uuid"] for f in solo_pendientes} == {str(pendiente.uuid)}
    todos = _dt_con_filtro_de_estado(api_admin, "").json()["data"]  # opcion "Todos los estados"
    assert {f["estado"] for f in todos} == {"PENDIENTE", "APROBADA"}


@pytest.mark.parametrize("comentario", [["x"], {"a": 1}])
def test_n2_comentario_que_no_es_texto_es_422_no_500(api_admin, solicitud, comentario):
    sol, _ = solicitud
    r = api_admin.post(
        f"{URL}{sol.uuid}/devolver-correccion/", {"comentario": comentario}, format="json"
    )
    assert r.status_code == 422
    sol.refresh_from_db()
    assert sol.estado == E.PENDIENTE


def test_n2_comentario_solo_espacios_sigue_siendo_comentario_requerido(api_admin, solicitud):
    sol, _ = solicitud
    r = api_admin.post(
        f"{URL}{sol.uuid}/devolver-correccion/", {"comentario": "   "}, format="json"
    )
    assert r.status_code == 422 and r.json()["error"] == "comentario_requerido"


def test_n2_observacion_que_no_es_texto_se_rechaza_al_aprobar(api_admin, solicitud):
    sol, _ = solicitud
    r = api_admin.post(f"{URL}{sol.uuid}/aprobar/", {"observacion": ["x"]}, format="json")
    assert r.status_code == 422
    sol.refresh_from_db()
    assert sol.estado == E.PENDIENTE


def test_n3_aprobar_una_solicitud_devuelta_es_409(api_admin, solicitud):
    sol, _ = solicitud
    api_admin.post(f"{URL}{sol.uuid}/devolver-correccion/", {"comentario": "x"}, format="json")
    r = api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json")
    assert r.status_code == 409
    assert r.json()["error"] == "estado_invalido"
    assert r.json()["estado_actual"] == E.DEVUELTA_CORRECCION
    sol.refresh_from_db()
    assert sol.estado == E.DEVUELTA_CORRECCION


def test_n3_devolver_una_solicitud_aprobada_es_409(api_admin, solicitud):
    sol, _ = solicitud
    api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json")
    r = api_admin.post(f"{URL}{sol.uuid}/devolver-correccion/", {"comentario": "x"}, format="json")
    assert r.status_code == 409 and r.json()["error"] == "estado_invalido"
    sol.refresh_from_db()
    assert sol.estado == E.APROBADA


def test_n3_repetir_la_misma_decision_sigue_siendo_idempotente(api_admin, solicitud):
    sol, _ = solicitud
    assert api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json").status_code == 200
    assert api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json").status_code == 200
    assert sol.historial.filter(evento="APROBADA").count() == 1

    otra, _ = _otra_solicitud(2, sol.solicitante.user)
    cuerpo = {"comentario": "falta anexo"}
    assert api_admin.post(f"{URL}{otra.uuid}/devolver-correccion/", cuerpo, format="json").status_code == 200
    assert api_admin.post(f"{URL}{otra.uuid}/devolver-correccion/", cuerpo, format="json").status_code == 200
    assert otra.historial.filter(evento="DEVUELTA_CORRECCION").count() == 1


@pytest.mark.parametrize(
    "accion, cuerpo",
    [("aprobar", {}), ("devolver-correccion", {"comentario": "x"})],
)
def test_n3_documento_borrado_es_409_y_la_solicitud_queda_cancelada(
    api_admin, solicitud, accion, cuerpo
):
    sol, cotizacion = solicitud
    Cotizacion.objects.filter(pk=cotizacion.pk).delete()
    r = api_admin.post(f"{URL}{sol.uuid}/{accion}/", cuerpo, format="json")
    assert r.status_code == 409 and r.json()["error"] == "documento_inexistente"
    sol.refresh_from_db()
    assert sol.estado == E.CANCELADA  # la cancelacion automatica se conserva
    assert api_admin.get(f"{URL}resumen/").json()["pendientes"] == 0


def test_n4_bandeja_y_detalle_no_hacen_consultas_por_fila(
    api_admin, solicitud, usuario_operador, usuario_admin
):
    perfil_admin = PerfilCRUDService.perfil_de(usuario_admin)

    def consultas_dt():
        with CaptureQueriesContext(connection) as ctx:
            assert api_admin.post(f"{URL}dt/", {"draw": 1, "start": 0, "length": 50}, format="json").status_code == 200
        return len(ctx)

    una_fila = consultas_dt()
    for n in range(10, 15):
        otra, _ = _otra_solicitud(n, usuario_operador)
        ApprovalBusinessService.aprobar(str(otra.uuid), perfil_admin)  # con aprobador
    seis_filas = consultas_dt()
    assert seis_filas == una_fila, f"{una_fila} consultas con 1 fila, {seis_filas} con 6"

    sol, _ = solicitud
    for _i in range(3):  # historial con varios eventos de distintos perfiles
        ApprovalBusinessService.devolver_para_correccion(str(sol.uuid), perfil_admin, "x")
    with CaptureQueriesContext(connection) as ctx:
        assert api_admin.get(f"{URL}{sol.uuid}/").status_code == 200
    assert len(ctx) <= 10, f"detalle: {len(ctx)} consultas"


# ------------------------------------------------------------------ reenvio con el documento cambiado (N5)
def test_n5_reenvio_sin_cambios_reutiliza_la_solicitud(solicitud):
    sol, cotizacion = solicitud
    ok, otra, code = ApprovalBusinessService.crear_solicitud(
        tipo_documento=T.COTIZACION, objeto_uuid=cotizacion.uuid, solicitante=sol.solicitante
    )
    assert ok and code == 200 and otra.pk == sol.pk
    assert SolicitudAprobacion.objects.filter(objeto_uuid=cotizacion.uuid).count() == 1


def test_n5_reenvio_con_el_documento_cambiado_reemplaza_la_solicitud(api_admin, solicitud):
    """Antes se reutilizaba la solicitud con el snapshot viejo y aprobar daba 409 para siempre."""
    sol, cotizacion = solicitud
    Cotizacion.objects.filter(pk=cotizacion.pk).update(total_con_impuestos=Decimal("250000.00"))
    assert api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json").status_code == 409

    ok, nueva, code = ApprovalBusinessService.crear_solicitud(
        tipo_documento=T.COTIZACION, objeto_uuid=cotizacion.uuid, solicitante=sol.solicitante
    )
    assert ok and code == 201 and nueva.pk != sol.pk
    assert nueva.snapshot_financiero["valor"] == "250000.00"
    sol.refresh_from_db()
    assert sol.estado == E.CANCELADA
    assert "Reemplazada" in sol.historial.get(evento="CANCELADA").observacion

    # Un admin con la revision vieja abierta recibe 409 (no aprueba a ciegas lo nuevo)...
    r = api_admin.post(f"{URL}{sol.uuid}/aprobar/", {}, format="json")
    assert r.status_code == 409 and r.json()["error"] == "estado_invalido"
    # ...y la nueva si se puede aprobar.
    assert api_admin.post(f"{URL}{nueva.uuid}/aprobar/", {}, format="json").status_code == 200
    assert api_admin.get(f"{URL}resumen/").json()["pendientes"] == 0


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
