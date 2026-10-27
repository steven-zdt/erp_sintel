"""
Fase 4 del conector DIAN: propuestas de correccion y su aprobacion. Aprobar o rechazar NO cambia el ERP.
Casos del plan: rol, rechazo sin cambios, aprobacion bloqueada si el documento cambio, una sola propuesta viva,
bitacora y politica de aprobacion (ADMIN aprueba solo lo suyo; lo del OPERADOR lo aprueba un ADMIN).
"""

import hashlib
from decimal import Decimal

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.contabilidad.models import AsientoContable
from apps.empresa.models import Sede
from apps.facturas.models import (
    ConciliacionDianLinea,
    Factura,
    FacturaImportBatch,
    FacturaImportRow,
    PropuestaCorreccion,
)
from apps.facturas.services.conciliacion_dian_service import ConciliacionDianService
from apps.facturas.services.propuesta_dian_service import PropuestaDianService, hash_factura
from apps.perfil.services.crud_service import PerfilCRUDService

NIT = "901123299"
CUFE_A = "a1" * 48
CUFE_C = "c3" * 48
URL = "/api/v1/facturas/propuestas-dian/"
T = PropuestaCorreccion.Tipo
S = PropuestaCorreccion.Estado


@pytest.fixture
def sintel(empresa):
    empresa.nit, empresa.dv = NIT, "1"
    empresa.save()
    return empresa


@pytest.fixture
def sede(db):
    return Sede.objects.create(nombre="Sede propuestas")


def _factura(sede, n=1, cufe=CUFE_A, total="119000", **extra):
    return Factura.objects.create(
        sede=sede,
        numero=f"PR-{n}",
        prefijo="PR",
        consecutivo=n,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        source_system=extra.pop("source_system", Factura.SourceSystem.OTRO_FACTURADOR),
        fecha_emision="2025-07-15T15:00:00Z",
        emisor_nit="900111222",
        emisor_razon_social="PROVEEDOR",
        receptor_nit=NIT,
        receptor_razon_social="SINTEL",
        subtotal=Decimal(total) / Decimal("1.19"),
        impuestos=Decimal(total) - Decimal(total) / Decimal("1.19"),
        total=Decimal(total),
        cufe=cufe,
        **extra,
    )


def _conciliar(filas, nombre="p.xlsx"):
    batch = FacturaImportBatch.objects.create(
        filename=nombre,
        format="xlsx",
        sha256=hashlib.sha256(repr((nombre, filas)).encode()).hexdigest(),
        status=FacturaImportBatch.Status.READY,
        rows_total=len(filas),
    )
    for i, f in enumerate(filas, start=1):
        FacturaImportRow.objects.create(
            batch=batch,
            row_number=i,
            raw_data={},
            normalized_data={
                "document_number": f["numero"],
                "issue_date": f.get("fecha", "2025-07-15"),
                "total": f.get("total", "119000"),
                "emitter_nit": "900111222",
                "receiver_nit": NIT,
                "cufe": f["cufe"],
            },
            status=FacturaImportRow.Status.VALID,
        )
    return ConciliacionDianService.ejecutar(batch)


@pytest.fixture
def con_diferencia(sintel, sede):
    """Linea POR_REVISAR: la DIAN dice 118.000, el ERP 119.000."""
    factura = _factura(sede)
    c = _conciliar([{"numero": "PR-1", "cufe": CUFE_A, "total": "118000"}])
    return factura, c.lineas.get(fila__isnull=False)


@pytest.fixture
def sin_factura(sintel, sede):
    c = _conciliar([{"numero": "PR-9", "cufe": CUFE_C}])
    return c.lineas.get(fila__isnull=False)


def _operador(usuario_operador):
    return PerfilCRUDService.perfil_de(usuario_operador), usuario_operador


# ------------------------------------------------------------------ servicio
@pytest.mark.django_db
def test_operador_propone_y_queda_pendiente_sin_tocar_el_erp(con_diferencia, usuario_operador):
    factura, linea = con_diferencia
    factura.refresh_from_db()
    antes = (hash_factura(factura), Factura.objects.count(), AsientoContable.objects.count())
    perfil, user = _operador(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.CORREGIR_DATOS, motivo="La DIAN trae otro total", perfil=perfil, user=user
    )
    assert p.estado == S.PENDIENTE
    assert p.valores_propuestos == {"total": "118000"}
    assert p.valores_actuales["total"].startswith("119000")
    assert p.hash_documento == hash_factura(factura)
    assert [e.accion for e in p.eventos.all()] == ["CREAR"]
    factura.refresh_from_db()
    assert (
        hash_factura(factura),
        Factura.objects.count(),
        AsientoContable.objects.count(),
    ) == antes


@pytest.mark.django_db
def test_lo_que_crea_un_admin_queda_aprobado_solo(con_diferencia, usuario_admin):
    _, linea = con_diferencia
    perfil = PerfilCRUDService.perfil_de(usuario_admin)
    p = PropuestaDianService.crear(
        linea,
        tipo=T.ACEPTAR_DIFERENCIA,
        motivo="Redondeo conocido",
        perfil=perfil,
        user=usuario_admin,
    )
    assert p.estado == S.APROBADA and p.resuelta_por_id == perfil.pk
    assert [e.accion for e in p.eventos.all()] == ["CREAR", "APROBAR"]


@pytest.mark.django_db
def test_aprobar_exige_admin_y_revalida_el_documento(
    con_diferencia, usuario_operador, usuario_admin
):
    factura, linea = con_diferencia
    perfil, user = _operador(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user
    )
    with pytest.raises(PermissionDenied):
        PropuestaDianService.aprobar(p, perfil=perfil, user=user)
    # la factura cambia despues de proponer: no se aprueba lo que ya no describe el documento
    Factura.objects.filter(pk=factura.pk).update(total=Decimal("120000"))
    factura.refresh_from_db()
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    with pytest.raises(ValidationError) as exc:
        PropuestaDianService.aprobar(p, perfil=admin, user=usuario_admin)
    assert "cambio" in str(exc.value.detail)
    p.refresh_from_db()
    assert p.estado == S.PENDIENTE


@pytest.mark.django_db
def test_aprobar_y_una_segunda_vez_no_repite(con_diferencia, usuario_operador, usuario_admin):
    _, linea = con_diferencia
    perfil, user = _operador(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.ACEPTAR_DIFERENCIA, motivo="ok", perfil=perfil, user=user
    )
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    PropuestaDianService.aprobar(p, perfil=admin, user=usuario_admin, nota="visto")
    with pytest.raises(ValidationError):
        PropuestaDianService.aprobar(p, perfil=admin, user=usuario_admin)
    with pytest.raises(ValidationError):
        PropuestaDianService.rechazar(p, perfil=admin, user=usuario_admin, motivo="tarde")
    p.refresh_from_db()
    assert p.estado == S.APROBADA and p.motivo_resolucion == "visto"
    assert p.eventos.count() == 2


@pytest.mark.django_db
def test_rechazar_pide_motivo_y_deja_proponer_otra_vez(
    con_diferencia, usuario_operador, usuario_admin
):
    factura, linea = con_diferencia
    perfil, user = _operador(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user
    )
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    with pytest.raises(ValidationError):
        PropuestaDianService.rechazar(p, perfil=admin, user=usuario_admin, motivo="  ")
    PropuestaDianService.rechazar(p, perfil=admin, user=usuario_admin, motivo="El ERP tiene razon")
    p.refresh_from_db()
    assert p.estado == S.RECHAZADA
    factura.refresh_from_db()
    assert hash_factura(factura) == p.hash_documento  # rechazar no cambia nada
    # rechazada ya no cuenta como viva
    otra = PropuestaDianService.crear(
        linea, tipo=T.ACEPTAR_DIFERENCIA, motivo="mejor aceptar", perfil=perfil, user=user
    )
    assert otra.estado == S.PENDIENTE


@pytest.mark.django_db
def test_una_sola_propuesta_viva_por_linea(con_diferencia, usuario_operador):
    _, linea = con_diferencia
    perfil, user = _operador(usuario_operador)
    PropuestaDianService.crear(linea, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user)
    with pytest.raises(ValidationError):
        PropuestaDianService.crear(
            linea, tipo=T.ACEPTAR_DIFERENCIA, motivo="y", perfil=perfil, user=user
        )
    assert PropuestaCorreccion.objects.filter(linea=linea).count() == 1


@pytest.mark.django_db
def test_cancelar_solo_el_autor_o_un_admin(con_diferencia, usuario_operador, usuario_admin):
    _, linea = con_diferencia
    perfil, user = _operador(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user
    )
    PropuestaDianService.cancelar(p, perfil=perfil, user=user)
    p.refresh_from_db()
    assert p.estado == S.CANCELADA
    with pytest.raises(ValidationError):  # ya no esta pendiente
        PropuestaDianService.cancelar(p, perfil=perfil, user=user)


@pytest.mark.django_db
def test_validaciones_por_tipo(con_diferencia, sin_factura, usuario_operador):
    _, con_dif = con_diferencia
    perfil, user = _operador(usuario_operador)
    with pytest.raises(ValidationError):  # sin motivo
        PropuestaDianService.crear(
            con_dif, tipo=T.CORREGIR_DATOS, motivo=" ", perfil=perfil, user=user
        )
    with pytest.raises(ValidationError):  # cargar XML sobre un documento que el ERP SI tiene
        PropuestaDianService.crear(con_dif, tipo=T.CARGAR_XML, motivo="x", perfil=perfil, user=user)
    with pytest.raises(ValidationError):  # campo que no difiere
        PropuestaDianService.crear(
            con_dif, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user, campos=["fecha"]
        )
    with pytest.raises(ValidationError):  # corregir sin factura
        PropuestaDianService.crear(
            sin_factura, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user
        )
    ok = PropuestaDianService.crear(
        sin_factura, tipo=T.CARGAR_XML, motivo="Falta el XML", perfil=perfil, user=user
    )
    assert ok.hash_documento == "" and ok.valores_propuestos["cufe"] == CUFE_C


@pytest.mark.django_db
def test_no_se_propone_sobre_una_linea_conciliada(sintel, sede, usuario_operador):
    _factura(sede)
    c = _conciliar([{"numero": "PR-1", "cufe": CUFE_A}])
    linea = c.lineas.get()
    assert linea.estado == ConciliacionDianLinea.Estado.CONCILIADO
    perfil, user = _operador(usuario_operador)
    with pytest.raises(ValidationError):
        PropuestaDianService.crear(
            linea, tipo=T.ACEPTAR_DIFERENCIA, motivo="x", perfil=perfil, user=user
        )


@pytest.mark.django_db
def test_advierte_si_la_factura_viene_de_un_xml(con_diferencia, usuario_operador):
    _, linea = con_diferencia
    perfil, user = _operador(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.CORREGIR_DATOS, motivo="x", perfil=perfil, user=user
    )
    assert any("XML" in a for a in p.advertencias)
    assert any("asiento" in a for a in p.advertencias)


# ------------------------------------------------------------------ API
@pytest.mark.django_db
def test_api_flujo_completo_con_roles(con_diferencia, api_operador, api_admin, api_visor):
    _, linea = con_diferencia
    cuerpo = {"linea_uuid": str(linea.uuid), "tipo": "CORREGIR_DATOS", "motivo": "Total de la DIAN"}
    assert api_visor.post(URL, cuerpo, format="json").status_code == 403
    r = api_operador.post(URL, cuerpo, format="json")
    assert r.status_code == 201, r.content
    uid = r.json()["uuid"]
    assert r.json()["estado"] == "PENDIENTE"
    # el operador no resuelve
    assert api_operador.post(f"{URL}{uid}/aprobar/", {}, format="json").status_code == 403
    assert (
        api_operador.post(f"{URL}{uid}/rechazar/", {"motivo": "x"}, format="json").status_code
        == 403
    )
    # el admin: rechazar exige motivo, aprobar no
    assert api_admin.post(f"{URL}{uid}/rechazar/", {}, format="json").status_code == 422
    r = api_admin.post(f"{URL}{uid}/aprobar/", {"motivo": "Correcto"}, format="json")
    assert r.status_code == 200 and r.json()["estado"] == "APROBADA"
    assert api_admin.post(f"{URL}{uid}/aprobar/", {}, format="json").status_code == 422
    det = api_admin.get(f"{URL}{uid}/").json()
    assert [e["accion"] for e in det["eventos"]] == ["CREAR", "APROBAR"]
    lista = api_admin.get(f"{URL}?estado=APROBADA&conciliacion={det['conciliacion_uuid']}").json()
    assert lista["count"] == 1
    assert api_admin.get(f"{URL}?conciliacion=no-es-uuid").json()["count"] == 0


@pytest.mark.django_db
def test_api_linea_expone_su_propuesta_y_su_uuid(con_diferencia, api_operador):
    _, linea = con_diferencia
    api_operador.post(
        URL,
        {"linea_uuid": str(linea.uuid), "tipo": "ACEPTAR_DIFERENCIA", "motivo": "ok"},
        format="json",
    )
    r = api_operador.get(f"/api/v1/facturas/conciliacion-dian/{linea.conciliacion.uuid}/lineas/")
    fila = r.json()["results"][0]
    assert fila["uuid"] == str(linea.uuid) and "id" not in fila
    assert fila["propuesta"]["estado"] == "PENDIENTE"


@pytest.mark.django_db
def test_api_errores_de_entrada(con_diferencia, api_operador):
    r = api_operador.post(
        URL,
        {
            "linea_uuid": "00000000-0000-0000-0000-000000000000",
            "tipo": "CORREGIR_DATOS",
            "motivo": "x",
        },
        format="json",
    )
    assert r.status_code == 404
    assert api_operador.post(URL, {"tipo": "XX"}, format="json").status_code == 400
    assert api_operador.delete(f"{URL}00000000-0000-0000-0000-000000000000/").status_code == 405
