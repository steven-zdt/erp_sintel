"""PLAN_ALCANCE_PROYECTO_ERP_SINTEL: ficha de alcance, gate, linea base y control de cambios."""

import datetime as dt

import pytest
from rest_framework.exceptions import ValidationError

from apps.proyectos.models import AlcanceProyectoVersion, Proyecto
from apps.proyectos.services import alcance_service as svc
from apps.proyectos.tests.alcance_datos import ALCANCE_COMPLETO

PRY = "/api/v1/proyectos/"


def _json(d):
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in d.items()}


@pytest.fixture
def abrir_aprobacion_inicio(monkeypatch):
    """Solo el gate de aprobacion economica (lo cubre test_fase1_viabilidad_aprobacion)."""
    from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService

    monkeypatch.setattr(
        ProyectoInicioAprobacionService, "can_enter_planeacion", staticmethod(lambda p: True)
    )


@pytest.fixture
def inicio(db):
    return Proyecto.objects.create(
        nombre="Alcance",
        fase_actual="INICIO",
        cliente_nombre="Cliente",
        fecha_inicio=dt.date.today(),
        responsable_comercial_id=1,
        responsable_tecnico_id=2,
    )


@pytest.fixture
def confirmado(inicio):
    for k, v in ALCANCE_COMPLETO.items():
        setattr(inicio, k, v)
    inicio.save()
    svc.confirmar_linea_base(inicio)
    inicio.refresh_from_db()
    return inicio


def test_ficha_vacia_lista_todo_lo_que_falta(inicio):
    f = svc.faltantes(inicio)
    assert "las actividades comprometidas" in f and "el tipo de trabajo" in f
    assert any("direccion" in x for x in f)


def test_ficha_completa_no_tiene_faltantes(inicio):
    for k, v in ALCANCE_COMPLETO.items():
        setattr(inicio, k, v)
    assert svc.faltantes(inicio) == []


def test_dependencias_condicionales(inicio):
    for k, v in ALCANCE_COMPLETO.items():
        setattr(inicio, k, v)
    inicio.modalidad_trabajo = "ALTURAS"
    inicio.requiere_permisos_especiales = True
    inicio.tipos_trabajo = ["OTRO"]
    f = svc.faltantes(inicio)
    assert any("alturas" in x for x in f)
    assert any("permisos especiales requeridos" in x for x in f)
    assert any("otro tipo de trabajo" in x for x in f)
    inicio.trabajo_presencial = False
    assert any("no es presencial" in x for x in svc.faltantes(inicio))


def test_validar_datos_rechaza_catalogo_correo_y_horas(inicio):
    with pytest.raises(ValidationError) as e:
        svc.validar_datos(
            inicio,
            {
                "tipos_trabajo": ["VOLAR"],
                "contacto_sitio_email": "no-es-correo",
                "horario_inicio": dt.time(18),
                "horario_fin": dt.time(8),
            },
        )
    assert {"tipos_trabajo", "contacto_sitio_email", "horario_fin"} <= set(e.value.detail)


def test_gate_pasa_con_ficha_completa_y_crea_linea_base(api_admin, inicio, abrir_aprobacion_inicio):
    r = api_admin.post(f"{PRY}{inicio.uuid}/avanzar-fase/", {"fase": "PLANEACION"}, format="json")
    assert r.status_code == 400 and "alcance_incompleto" in str(r.json())
    r = api_admin.patch(f"{PRY}{inicio.uuid}/", _json(ALCANCE_COMPLETO), format="json")
    assert r.status_code == 200, r.content
    r = api_admin.post(f"{PRY}{inicio.uuid}/avanzar-fase/", {"fase": "PLANEACION"}, format="json")
    assert r.status_code == 200, r.content
    inicio.refresh_from_db()
    assert inicio.alcance_version == 1 and inicio.alcance_confirmado_en
    v = inicio.versiones_alcance.get()
    assert v.tipo_cambio == "CONFIRMACION" and v.contenido["exclusiones"] == "Obra civil."


def test_linea_base_idempotente(confirmado):
    svc.confirmar_linea_base(confirmado)
    assert AlcanceProyectoVersion.objects.filter(proyecto=confirmado).count() == 1


def test_patch_normal_no_modifica_alcance_confirmado(api_admin, confirmado):
    r = api_admin.patch(f"{PRY}{confirmado.uuid}/", {"exclusiones": "Otra"}, format="json")
    assert r.status_code in (400, 422) and "alcance_confirmado" in str(r.json())
    confirmado.refresh_from_db()
    assert confirmado.exclusiones == "Obra civil."


def test_patch_normal_si_permite_fechas_y_otros_campos(api_admin, confirmado):
    nueva = (dt.date.today() + dt.timedelta(days=60)).isoformat()
    r = api_admin.patch(f"{PRY}{confirmado.uuid}/", {"fecha_fin_estimada": nueva}, format="json")
    assert r.status_code == 200, r.content


def test_cambio_exige_motivo_tipo_y_referencia(confirmado):
    with pytest.raises(ValidationError):
        svc.registrar_cambio(confirmado, {"exclusiones": "X"}, "ACLARACION", "")
    with pytest.raises(ValidationError):
        svc.registrar_cambio(confirmado, {"exclusiones": "X"}, "CAMBIO_ALCANCE", "motivo")
    with pytest.raises(ValidationError):
        svc.registrar_cambio(confirmado, {"exclusiones": "X"}, "INVENTADO", "motivo")
    with pytest.raises(ValidationError):  # sin cambios reales
        svc.registrar_cambio(confirmado, {"exclusiones": "Obra civil."}, "ACLARACION", "m")


def test_cambio_crea_version_con_antes_y_despues(confirmado):
    v = svc.registrar_cambio(
        confirmado,
        {"exclusiones": "Obra civil y pintura."},
        "CAMBIO_ALCANCE",
        "El cliente pidio excluir pintura",
        referencia="Correo 2026-12-09",
    )
    assert v.version == 2
    assert v.cambios["exclusiones"] == {"antes": "Obra civil.", "despues": "Obra civil y pintura."}
    confirmado.refresh_from_db()
    assert confirmado.alcance_version == 2 and confirmado.exclusiones == "Obra civil y pintura."
    assert confirmado.versiones_alcance.count() == 2


def test_cambio_no_puede_dejar_el_alcance_incompleto(confirmado):
    with pytest.raises(ValidationError):
        svc.registrar_cambio(confirmado, {"exclusiones": ""}, "ACLARACION", "m")
    confirmado.refresh_from_db()
    assert confirmado.exclusiones == "Obra civil." and confirmado.alcance_version == 1


def test_endpoints_de_cambio_y_versiones(api_admin, confirmado):
    url = f"{PRY}{confirmado.uuid}/alcance-cambio/"
    r = api_admin.post(
        url,
        {"exclusiones": "Nueva", "tipo_cambio": "ACLARACION", "motivo": "Se aclara"},
        format="json",
    )
    assert r.status_code == 201, r.content
    r = api_admin.get(f"{PRY}{confirmado.uuid}/alcance-versiones/")
    assert r.status_code == 200 and [v["version"] for v in r.json()] == [2, 1]


def test_visor_no_registra_cambios(api_visor, confirmado):
    r = api_visor.post(
        f"{PRY}{confirmado.uuid}/alcance-cambio/",
        {"exclusiones": "Z", "tipo_cambio": "ACLARACION", "motivo": "m"},
        format="json",
    )
    assert r.status_code == 403


def test_formulario_muestra_la_ficha_con_los_valores_guardados(api_admin, inicio):
    inicio.sitio_direccion = "Carrera 7 # 80-10"
    inicio.tipos_trabajo = ["INSTALACION", "RETIRO"]
    inicio.dias_autorizados = ["LUN", "MAR"]
    inicio.save()
    r = api_admin.get(f"{PRY}gestor-offcanvas/?uuid={inicio.uuid}")
    html = r.content.decode()
    assert r.status_code == 200
    assert "1. Alcance del proyecto" in html and "Cotización y Alcance" not in html
    assert 'id="pry-alcance-ficha"' in html and "Carrera 7 # 80-10" in html
    assert 'data-confirmado="0"' in html and "pry-alcance-btn-cambiar" not in html
    assert 'id="pry-tt-RETIRO" value="RETIRO" checked' in html
    assert html.count('name="fecha_fin_estimada"') == 1


def test_formulario_de_alcance_confirmado_queda_bloqueado_y_con_historial(api_admin, confirmado):
    svc.registrar_cambio(confirmado, {"exclusiones": "Nueva"}, "ACLARACION", "Se aclara")
    html = api_admin.get(f"{PRY}gestor-offcanvas/?uuid={confirmado.uuid}").content.decode()
    assert 'data-confirmado="1"' in html and "pry-alcance-btn-cambiar" in html
    assert '<fieldset id="pry-alcance-ficha" disabled' in html
    assert "Historial del alcance (2)" in html and "Se aclara" in html


def test_sin_permisos_no_admite_permisos_contradictorios(inicio):
    with pytest.raises(ValidationError) as e:
        svc.validar_datos(
            inicio, {"requiere_permisos_especiales": False, "permisos_especiales": ["ELECTRICO"]}
        )
    assert "permisos_especiales" in e.value.detail
    svc.validar_datos(
        inicio, {"requiere_permisos_especiales": True, "permisos_especiales": ["ELECTRICO"]}
    )


def test_operador_no_registra_cambios_de_alcance(api_operador, confirmado):
    r = api_operador.post(
        f"{PRY}{confirmado.uuid}/alcance-cambio/",
        {"exclusiones": "Z", "tipo_cambio": "ACLARACION", "motivo": "m"},
        format="json",
    )
    assert r.status_code == 403
