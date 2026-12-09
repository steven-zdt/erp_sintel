"""
Plantillas de gobernanza de proyecto: una vigente por tipo de servicio (mas la general) que fija que
debe traer el proyecto, los limites del contrato y lo que se exige para avanzar de fase. Cada
proyecto guarda una copia de las reglas con las que se creo.
"""

import copy
from decimal import Decimal
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError

from apps.core.eliminacion import eliminar_en_cascada
from apps.proyectos.choices.ambito_plantilla import (
    AMBITOS_PLANTILLA_PROYECTO,
    TIPOS_SERVICIO_PROYECTO,
)
from apps.proyectos.models import PlantillaProyecto, Proyecto
from apps.proyectos.services.business_service import (
    cambiar_fase_proyecto,
    orchestrate_create_proyecto,
)
from apps.proyectos.services.plantilla_parametros import (
    ReglasProyecto,
    parametros_defecto,
    validar_parametros,
)
from apps.proyectos.services.plantilla_service import (
    GobernanzaProyecto,
    PlantillaProyectoService,
    resolver,
)

# Datos de la Fase 0 (registro) que exige toda captura manual de un proyecto.
REGISTRO = {
    "cliente_nombre": "Cliente Test",
    "fecha_inicio": "2026-01-15",
    "responsable_comercial_id": 1,
    "responsable_comercial_nombre": "Asesor Test",
}

PROYECTOS = "/api/v1/proyectos/"
PLANTILLAS = "/api/v1/proyectos/plantillas/"


def _parametros(ambito, **cambios):
    p = copy.deepcopy(PlantillaProyecto.objects.get(ambito=ambito, activa=True).parametros)
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaProyectoService.crear(
        nombre=f"Prueba {ambito}", ambito=ambito, parametros=_parametros(ambito, **cambios)
    )
    return PlantillaProyectoService.activar(plantilla)


def _cuerpo(**extra):
    return {"nombre": "Proyecto gobernado", "tipo_servicio": "INSTALACION", **REGISTRO, **extra}


# ── Esquema, siembra y valores por defecto ─────────────────────────────────────────────────────


def test_los_tipos_de_servicio_coinciden_con_el_modelo():
    assert {c for c, _ in TIPOS_SERVICIO_PROYECTO} == {c for c, _ in Proyecto.TIPO_SERVICIO}


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_ambito():
    ambitos = set(PlantillaProyecto.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {c for c, _ in AMBITOS_PLANTILLA_PROYECTO}


def test_defecto_es_el_comportamiento_previo():
    d = parametros_defecto()
    assert not any(d["requisitos"].values())
    assert not any(d["contrato"].values())
    # Excepcion decidida por el usuario (2026-12-09): visita tecnica y acta de preinstalacion son
    # obligatorias por defecto para pasar a Ejecucion, y el diseno de instalacion (lote 2) igual;
    # cada plantilla puede desactivarlos.
    assert d["fases"].pop("planeacion_exige_visita_acta") is True
    assert d["fases"].pop("planeacion_exige_diseno") is True
    assert not any(d["fases"].values())


def test_validar_parametros_rechaza_lo_invalido():
    for malo in (
        {"inventada": {"x": 1}},
        {"requisitos": {"no_existe": True}},
        {"requisitos": {"cliente": "si"}},
        {"contrato": {"valor_minimo": -1}},
        {"contrato": {"duracion_maxima_dias": 99999}},
        {"fases": {"cierre_avance_minimo_pct": 101}},
        {"fases": {"ejecucion_margen_minimo_pct": True}},
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros(None) == parametros_defecto()
    assert ReglasProyecto({"contrato": {"valor_maximo": 5}}).dec("contrato", "valor_maximo") == 5


# ── Resolucion y versionado ────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_del_tipo_y_cae_a_la_general():
    plantilla, _ = resolver("MANTENIMIENTO")
    assert plantilla.ambito == "MANTENIMIENTO"
    PlantillaProyecto.objects.filter(ambito="MANTENIMIENTO").delete()
    plantilla, _ = resolver("MANTENIMIENTO")
    assert plantilla.ambito == "GENERAL"
    PlantillaProyecto.objects.all().delete()
    plantilla, reglas = resolver("MANTENIMIENTO")
    assert plantilla is None and reglas.datos == parametros_defecto()


@pytest.mark.django_db
def test_duplicar_activar_y_eliminar():
    base = PlantillaProyecto.objects.get(ambito="CONSULTORIA", activa=True)
    copia = PlantillaProyectoService.duplicar(base)
    assert copia.version == base.version + 1 and not copia.activa
    PlantillaProyectoService.activar(copia)
    base.refresh_from_db()
    assert copia.activa and not base.activa
    eliminar_en_cascada(base)
    assert not PlantillaProyecto.objects.filter(pk=base.pk).exists()


# ── Validacion al crear y editar ───────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_requisitos_al_crear_y_copia_en_el_proyecto(api_admin):
    plantilla = _nueva_plantilla("INSTALACION", requisitos={"descripcion": True, "sede": True})
    r = api_admin.post(PROYECTOS, _cuerpo(), format="json")
    assert r.status_code == 400, r.content
    errores = str(r.json())
    assert "descripcion" in errores and "sede" in errores

    r = api_admin.post(PROYECTOS, _cuerpo(descripcion="Con descripcion"), format="json")
    assert r.status_code == 400 and "sede" in str(r.json())

    from apps.empresa.models import Sede

    sede = Sede.objects.create(nombre="Sede gobernanza")
    r = api_admin.post(
        PROYECTOS, _cuerpo(descripcion="Con descripcion", sede=str(sede.uuid)), format="json"
    )
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    assert cuerpo["plantilla"] == str(plantilla.uuid)
    assert cuerpo["plantilla_snapshot"]["parametros"]["requisitos"]["descripcion"] is True
    assert "plantilla_uuid" not in cuerpo

    # Editar la plantilla no cambia lo ya creado
    PlantillaProyectoService.actualizar(
        plantilla, {"parametros": _parametros("INSTALACION", requisitos={"descripcion": False})}
    )
    proyecto = Proyecto.objects.get(uuid=cuerpo["uuid"])
    assert proyecto.plantilla_snapshot["parametros"]["requisitos"]["descripcion"] is True


@pytest.mark.django_db
def test_limites_de_valor_y_duracion(api_admin):
    _nueva_plantilla(
        "INSTALACION",
        contrato={"valor_minimo": 1000, "valor_maximo": 5000, "duracion_maxima_dias": 30},
    )
    for valor, esperado in (("500", 400), ("6000", 400), ("2000", 201)):
        r = api_admin.post(PROYECTOS, _cuerpo(valor_contrato_proyectado=valor), format="json")
        assert r.status_code == esperado, (valor, r.content)
    r = api_admin.post(
        PROYECTOS,
        _cuerpo(
            valor_contrato_proyectado="2000",
            fecha_inicio="2026-01-01",
            fecha_fin_estimada="2026-03-01",
        ),
        format="json",
    )
    assert r.status_code == 400 and "fecha_fin_estimada" in str(r.json())


@pytest.mark.django_db
def test_editar_rige_por_la_copia_y_solo_valida_lo_enviado(api_admin):
    _nueva_plantilla("INSTALACION", requisitos={"descripcion": True})
    r = api_admin.post(PROYECTOS, _cuerpo(descripcion="alcance"), format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    # Editar otro campo no choca con la regla; vaciar la descripcion si
    assert (
        api_admin.patch(f"{PROYECTOS}{uuid}/", {"nombre": "Otro"}, format="json").status_code == 200
    )
    r = api_admin.patch(f"{PROYECTOS}{uuid}/", {"descripcion": ""}, format="json")
    assert r.status_code in (400, 422), r.content
    # Un proyecto anterior a las plantillas (sin copia) no se valida
    Proyecto.objects.filter(uuid=uuid).update(plantilla=None, plantilla_snapshot=None)
    r = api_admin.patch(f"{PROYECTOS}{uuid}/", {"descripcion": ""}, format="json")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_cambiar_el_tipo_de_servicio_toma_la_plantilla_del_tipo_nuevo(api_admin):
    _nueva_plantilla("CONSULTORIA", requisitos={"descripcion": True})
    r = api_admin.post(PROYECTOS, _cuerpo(), format="json")
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{PROYECTOS}{uuid}/", {"tipo_servicio": "CONSULTORIA"}, format="json")
    assert r.status_code in (400, 422) and "descripcion" in str(r.json())
    r = api_admin.patch(
        f"{PROYECTOS}{uuid}/",
        {"tipo_servicio": "CONSULTORIA", "descripcion": "alcance"},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert Proyecto.objects.get(uuid=uuid).plantilla_snapshot["ambito"] == "CONSULTORIA"


@pytest.mark.django_db
def test_flujo_automatico_no_valida_pero_guarda_la_copia():
    _nueva_plantilla("PROYECTO_INTEGRAL", requisitos={"cliente": True, "sede": True})
    proyecto = orchestrate_create_proyecto({"nombre": "Desde cotizacion"})
    assert proyecto.plantilla.ambito == "PROYECTO_INTEGRAL"
    assert proyecto.plantilla_snapshot["parametros"]["requisitos"]["sede"] is True


# ── Avance de fase ─────────────────────────────────────────────────────────────────────────────


def test_exigencias_de_planeacion_cierre_y_ejecucion():
    reglas = ReglasProyecto(
        {
            "fases": {
                "planeacion_exige_supervisor": True,
                "planeacion_exige_proveedor": True,
                "planeacion_exige_cotizacion": True,
                "ejecucion_margen_minimo_pct": 20,
                "cierre_avance_minimo_pct": 90,
            }
        }
    )
    vacio = SimpleNamespace(
        supervisor_id=None,
        proveedor_id=None,
        cotizacion_id=None,
        margen_planeado=Decimal("10"),
        porcentaje_avance=50,
    )
    with pytest.raises(ValidationError) as exc:
        GobernanzaProyecto.validar_avance_de_fase(reglas, vacio, "INICIO", "PLANEACION")
    assert all(t in str(exc.value.detail) for t in ("supervisor", "proveedor", "cotización"))
    with pytest.raises(ValidationError):
        GobernanzaProyecto.validar_avance_de_fase(reglas, vacio, "PLANEACION", "EJECUCION")
    with pytest.raises(ValidationError):
        GobernanzaProyecto.validar_avance_de_fase(reglas, vacio, "EJECUCION", "CIERRE")
    completo = SimpleNamespace(
        supervisor_id=1,
        proveedor_id=1,
        cotizacion_id=1,
        margen_planeado=Decimal("25"),
        porcentaje_avance=95,
    )
    for desde, hacia in (
        ("INICIO", "PLANEACION"),
        ("PLANEACION", "EJECUCION"),
        ("EJECUCION", "CIERRE"),
    ):
        GobernanzaProyecto.validar_avance_de_fase(reglas, completo, desde, hacia)


@pytest.mark.django_db
def test_avanzar_fase_exige_el_margen_de_la_plantilla(api_admin, gate_inicio_abierto):
    _nueva_plantilla("INSTALACION", fases={"ejecucion_margen_minimo_pct": 20})
    proyecto = orchestrate_create_proyecto(
        {"nombre": "Margen", "tipo_servicio": "INSTALACION", "fase_actual": "PLANEACION"}
    )
    r = api_admin.post(
        f"{PROYECTOS}{proyecto.uuid}/avanzar-fase/", {"fase": "EJECUCION"}, format="json"
    )
    assert r.status_code == 400 and "plantilla_exige_requisitos" in str(r.json()), r.content
    Proyecto.objects.filter(pk=proyecto.pk).update(margen_planeado=Decimal("30"))
    proyecto.refresh_from_db()
    cambiar_fase_proyecto(proyecto, "EJECUCION")
    assert Proyecto.objects.get(pk=proyecto.pk).fase_actual == "EJECUCION"


# ── API ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_api_crud_permisos_y_aplicable(api_admin, api_operador, api_visor):
    cuerpo = {
        "nombre": "API consultoria",
        "ambito": "CONSULTORIA",
        "parametros": {"requisitos": {"cliente": True}},
    }
    assert api_operador.post(PLANTILLAS, cuerpo, format="json").status_code == 403
    assert api_visor.get(PLANTILLAS).status_code == 200

    r = api_admin.post(PLANTILLAS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{PLANTILLAS}{uuid}/", {"descripcion": "motivo"}, format="json")
    assert r.status_code == 200 and r.json()["descripcion"] == "motivo", r.content
    assert api_admin.post(f"{PLANTILLAS}{uuid}/activar/", {}, format="json").status_code == 200

    r = api_operador.get(PLANTILLAS + "aplicable/", {"tipo": "CONSULTORIA"})
    assert r.status_code == 200
    assert r.json()["parametros"]["requisitos"]["cliente"] is True
    r = api_operador.get(PLANTILLAS + "esquema/")
    assert r.status_code == 200 and r.json()["esquema"]
