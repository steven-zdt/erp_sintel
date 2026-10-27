"""
Fase 5 del conector DIAN: aplicacion controlada de propuestas aprobadas.
La correccion solo toca facturas de listado (sin XML), sin asiento y fuera de periodos cerrados; una sola vez.
"""

from decimal import Decimal

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.contabilidad.models import AsientoContable, PeriodoContable
from apps.empresa.models import Sede
from apps.facturas.models import Factura, PropuestaCorreccion
from apps.facturas.services.aplicacion_dian_service import AplicacionDianService
from apps.facturas.services.propuesta_dian_service import PropuestaDianService
from apps.facturas.tests.test_propuestas_dian import CUFE_A, CUFE_C, NIT, _conciliar, _factura
from apps.perfil.services.crud_service import PerfilCRUDService


@pytest.fixture
def sintel(empresa):
    empresa.nit, empresa.dv = NIT, "1"
    empresa.save()
    return empresa


@pytest.fixture
def sede(db):
    return Sede.objects.create(nombre="Sede aplicacion")


T = PropuestaCorreccion.Tipo
S = PropuestaCorreccion.Estado
URL = "/api/v1/facturas/propuestas-dian/"


def _aprobada(linea, tipo, admin, motivo="Corregir segun la DIAN", campos=None):
    """Una propuesta aprobada (la crea un ADMIN: queda aprobada sola)."""
    perfil = PerfilCRUDService.perfil_de(admin)
    return PropuestaDianService.crear(
        linea, tipo=tipo, motivo=motivo, perfil=perfil, user=admin, campos=campos
    ), perfil


@pytest.fixture
def listado_con_diferencia(sintel, sede):
    """Factura de listado (sin XML) con total 119.000; la DIAN dice 118.000."""
    factura = _factura(sede, source_system=Factura.SourceSystem.DIAN_LISTADO)
    Factura.objects.filter(pk=factura.pk).update(subtotal=Decimal("0"), impuestos=Decimal("0"))
    factura.refresh_from_db()
    c = _conciliar([{"numero": "PR-1", "cufe": CUFE_A, "total": "118000", "fecha": "2025-07-16"}])
    return factura, c.lineas.get(fila__isnull=False)


@pytest.mark.django_db
def test_corrige_total_y_fecha_de_una_factura_de_listado(listado_con_diferencia, usuario_admin):
    factura, linea = listado_con_diferencia
    p, perfil = _aprobada(linea, T.CORREGIR_DATOS, usuario_admin)
    assert set(p.valores_propuestos) == {"fecha", "total"}
    AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    p.refresh_from_db()
    factura.refresh_from_db()
    assert p.estado == S.APLICADA
    assert factura.total == Decimal("118000")
    assert factura.fecha_emision.astimezone().date().isoformat() == "2025-07-16"
    assert {c["campo"] for c in p.resultado["cambios"]} == {"fecha", "total"}
    assert [e.accion for e in p.eventos.all()][-1] == "APLICAR"


@pytest.mark.django_db
def test_no_se_aplica_dos_veces(listado_con_diferencia, usuario_admin):
    factura, linea = listado_con_diferencia
    p, perfil = _aprobada(linea, T.CORREGIR_DATOS, usuario_admin, campos=["total"])
    AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    with pytest.raises(ValidationError) as exc:
        AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    assert "ya fue aplicada" in str(exc.value.detail)
    assert p.eventos.filter(accion="APLICAR").count() == 1


@pytest.mark.django_db
def test_solo_un_admin_aplica_y_solo_lo_aprobado(
    listado_con_diferencia, usuario_admin, usuario_operador
):
    factura, linea = listado_con_diferencia
    oper = PerfilCRUDService.perfil_de(usuario_operador)
    p = PropuestaDianService.crear(
        linea, tipo=T.CORREGIR_DATOS, motivo="x", perfil=oper, user=usuario_operador
    )
    assert p.estado == S.PENDIENTE
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    with pytest.raises(ValidationError):  # pendiente: nadie la aprobo todavia
        AplicacionDianService.aplicar(p, perfil=admin, user=usuario_admin)
    PropuestaDianService.aprobar(p, perfil=admin, user=usuario_admin)
    with pytest.raises(PermissionDenied):
        AplicacionDianService.aplicar(p, perfil=oper, user=usuario_operador)
    factura.refresh_from_db()
    assert factura.total == Decimal("119000")  # nada cambio


@pytest.mark.django_db
def test_factura_con_xml_no_se_corrige(sintel, sede, usuario_admin):
    factura = _factura(sede)  # viene de un XML (otro facturador)
    c = _conciliar([{"numero": "PR-1", "cufe": CUFE_A, "total": "118000"}])
    p, perfil = _aprobada(c.lineas.get(fila__isnull=False), T.CORREGIR_DATOS, usuario_admin)
    with pytest.raises(ValidationError) as exc:
        AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    assert "inmutables" in str(exc.value.detail)
    p.refresh_from_db()
    factura.refresh_from_db()
    assert p.estado == S.APROBADA and factura.total == Decimal("119000")


@pytest.mark.django_db
def test_factura_con_asiento_no_se_corrige(listado_con_diferencia, usuario_admin):
    factura, linea = listado_con_diferencia
    p, perfil = _aprobada(linea, T.CORREGIR_DATOS, usuario_admin)
    AsientoContable.objects.create(
        numero="AS-D1",
        fecha="2025-07-15",
        descripcion="x",
        estado="BORRADOR",
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=factura.id,
    )
    with pytest.raises(ValidationError) as exc:
        AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    assert "asiento" in str(exc.value.detail)
    factura.refresh_from_db()
    assert factura.total == Decimal("119000")


@pytest.mark.django_db
def test_periodo_cerrado_bloquea_la_correccion(listado_con_diferencia, usuario_admin):
    factura, linea = listado_con_diferencia
    p, perfil = _aprobada(linea, T.CORREGIR_DATOS, usuario_admin, campos=["total"])
    PeriodoContable.objects.create(
        periodo="2025-07", fecha_inicio="2025-07-01", fecha_fin="2025-07-31", estado="CERRADO"
    )
    with pytest.raises(ValidationError) as exc:
        AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    assert "CERRADO" in str(exc.value.detail)
    factura.refresh_from_db()
    assert factura.total == Decimal("119000")


@pytest.mark.django_db
def test_si_la_factura_cambio_despues_de_aprobar_no_se_aplica(
    listado_con_diferencia, usuario_admin
):
    factura, linea = listado_con_diferencia
    p, perfil = _aprobada(linea, T.CORREGIR_DATOS, usuario_admin, campos=["total"])
    Factura.objects.filter(pk=factura.pk).update(total=Decimal("120000"))
    with pytest.raises(ValidationError) as exc:
        AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    assert "cambio" in str(exc.value.detail)
    p.refresh_from_db()
    assert p.estado == S.APROBADA


@pytest.mark.django_db
def test_aceptar_diferencia_deja_constancia_sin_cambios(listado_con_diferencia, usuario_admin):
    factura, linea = listado_con_diferencia
    p, perfil = _aprobada(linea, T.ACEPTAR_DIFERENCIA, usuario_admin, motivo="Redondeo")
    AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    p.refresh_from_db()
    factura.refresh_from_db()
    assert p.estado == S.APLICADA and p.resultado["cambios"] == []
    assert factura.total == Decimal("119000")


@pytest.mark.django_db
def test_cargar_xml_se_aplica_solo_cuando_el_xml_ya_esta(sintel, sede, usuario_admin):
    c = _conciliar([{"numero": "PR-9", "cufe": CUFE_C}])
    linea = c.lineas.get(fila__isnull=False)
    p, perfil = _aprobada(linea, T.CARGAR_XML, usuario_admin, motivo="Falta el XML")
    with pytest.raises(ValidationError) as exc:
        AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    assert "carga primero el XML" in str(exc.value.detail)
    cargada = _factura(sede, n=9, cufe=CUFE_C)  # llega por el camino habitual
    AplicacionDianService.aplicar(p, perfil=perfil, user=usuario_admin)
    p.refresh_from_db()
    assert p.estado == S.APLICADA and p.resultado["factura_uuid"] == str(cargada.uuid)


# ------------------------------------------------------------------ API
@pytest.mark.django_db
def test_api_aplicar_con_roles(listado_con_diferencia, api_admin, api_operador, api_visor):
    factura, linea = listado_con_diferencia
    r = api_operador.post(
        URL,
        {
            "linea_uuid": str(linea.uuid),
            "tipo": "CORREGIR_DATOS",
            "motivo": "Total de la DIAN",
            "campos": ["total"],
        },
        format="json",
    )
    uid = r.json()["uuid"]
    assert api_admin.post(f"{URL}{uid}/aplicar/", {}, format="json").status_code == 422  # pendiente
    assert api_admin.post(f"{URL}{uid}/aprobar/", {}, format="json").status_code == 200
    assert api_operador.post(f"{URL}{uid}/aplicar/", {}, format="json").status_code == 403
    assert api_visor.post(f"{URL}{uid}/aplicar/", {}, format="json").status_code == 403
    r = api_admin.post(f"{URL}{uid}/aplicar/", {}, format="json")
    assert r.status_code == 200 and r.json()["estado"] == "APLICADA"
    assert r.json()["resultado"]["cambios"][0]["campo"] == "total"
    assert api_admin.post(f"{URL}{uid}/aplicar/", {}, format="json").status_code == 422
    factura.refresh_from_db()
    assert factura.total == Decimal("118000")
