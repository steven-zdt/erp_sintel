"""
Plantillas de gobernanza de cotizacion: una vigente por tipo de cotizacion (mixto, productos,
servicios) mas la general, con lo que debe traer la cotizacion, IVA y AIU por defecto y sus topes,
la utilidad por item y lo que se exige para enviarla. Cada cotizacion guarda una copia.
"""

import copy
import pathlib
import re
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.cotizaciones.choices.ambito_plantilla import (
    AMBITOS_PLANTILLA_COTIZACION,
    TIPOS_COTIZACION,
)
from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion, CotizacionItem, PlantillaCotizacion
from apps.cotizaciones.services import CotizacionService
from apps.cotizaciones.services.plantilla_parametros import (
    ReglasCotizacion,
    parametros_defecto,
    validar_parametros,
)
from apps.cotizaciones.services.plantilla_service import (
    GobernanzaCotizacion,
    PlantillaCotizacionService,
    resolver,
)

COTIZACIONES = "/api/v1/cotizaciones/"
PLANTILLAS = "/api/v1/cotizaciones/plantillas/"
ITEMS = "/api/v1/cotizaciones/items/"


@pytest.fixture
def perfil(db):
    return ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Perfil gobernanza", dias_validez=15
    )


def _parametros(ambito, **cambios):
    p = copy.deepcopy(PlantillaCotizacion.objects.get(ambito=ambito, activa=True).parametros)
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaCotizacionService.crear(
        nombre=f"Prueba {ambito}", ambito=ambito, parametros=_parametros(ambito, **cambios)
    )
    return PlantillaCotizacionService.activar(plantilla)


def _cuerpo(perfil, **extra):
    return {
        "configuracion": str(perfil.uuid),
        "tipo_cotizacion": "SERVICIOS",
        "tercero_nombre": "Tercero Gob",
        **extra,
    }


# ── Esquema, siembra y valores por defecto ─────────────────────────────────────────────────────


def test_el_editor_ofrece_los_mismos_tipos_que_las_plantillas():
    html = pathlib.Path(
        "apps/cotizaciones/templates/cotizaciones/editor_cotizacion.html"
    ).read_text(encoding="utf-8")
    en_editor = set(
        re.findall(r'<option value="([A-Z]+)"[^>]*>(?:Mixto|Productos|Servicios)', html)
    )
    assert en_editor == {c for c, _ in TIPOS_COTIZACION}


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_ambito():
    ambitos = set(PlantillaCotizacion.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {c for c, _ in AMBITOS_PLANTILLA_COTIZACION}


def test_defecto_es_el_comportamiento_previo():
    d = parametros_defecto()
    assert d["impuestos"]["iva_defecto_pct"] == 19 and d["impuestos"]["iva_editable"] is True
    assert not any(d["requisitos"].values()) and not any(d["envio"].values())
    assert not any(d["items"].values())
    assert d["impuestos"]["aiu_maximo_pct"] == 0


def test_validar_parametros_rechaza_lo_invalido():
    for malo in (
        {"inventada": {"x": 1}},
        {"requisitos": {"no_existe": True}},
        {"requisitos": {"sede": "si"}},
        {"impuestos": {"iva_defecto_pct": 101}},
        {"items": {"utilidad_minima_pct": -1}},
        {"envio": {"valor_minimo": True}},
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros(None) == parametros_defecto()
    assert ReglasCotizacion({"envio": {"valor_minimo": 5}}).dec("envio", "valor_minimo") == 5


# ── Resolucion y versionado ────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_del_tipo_y_cae_a_la_general():
    plantilla, _ = resolver("PRODUCTOS")
    assert plantilla.ambito == "PRODUCTOS"
    PlantillaCotizacion.objects.filter(ambito="PRODUCTOS").delete()
    plantilla, _ = resolver("PRODUCTOS")
    assert plantilla.ambito == "GENERAL"
    PlantillaCotizacion.objects.all().delete()
    plantilla, reglas = resolver("PRODUCTOS")
    assert plantilla is None and reglas.datos == parametros_defecto()


@pytest.mark.django_db
def test_duplicar_activar_y_eliminar():
    base = PlantillaCotizacion.objects.get(ambito="MIXTO", activa=True)
    copia = PlantillaCotizacionService.duplicar(base)
    assert copia.version == base.version + 1 and not copia.activa
    PlantillaCotizacionService.activar(copia)
    base.refresh_from_db()
    assert copia.activa and not base.activa
    with pytest.raises(ValidationError):
        PlantillaCotizacionService.eliminar(copia)  # la vigente no se borra
    PlantillaCotizacionService.eliminar(base)


# ── Creacion y edicion ─────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_requisitos_al_crear_y_copia_en_la_cotizacion(api_admin, perfil):
    plantilla = _nueva_plantilla("SERVICIOS", requisitos={"cliente_registrado": True})
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    assert r.status_code in (400, 422) and "cliente" in str(r.json()), r.content

    from apps.clientes.models import Cliente

    cliente = Cliente.objects.create(
        razon_social="Cliente Gob",
        numero_documento="900111222",
        tipo_documento="NIT",
        tipo_persona="JURIDICA",
    )
    cuerpo = _cuerpo(perfil, cliente=str(cliente.uuid), tercero_nombre="")
    r = api_admin.post(COTIZACIONES, cuerpo, format="json")
    assert r.status_code == 201, r.content
    cot = r.json()
    assert cot["plantilla"] == str(plantilla.uuid)
    assert cot["plantilla_snapshot"]["parametros"]["requisitos"]["cliente_registrado"] is True
    assert "plantilla_uuid" not in cot

    # Editar la plantilla no cambia lo ya creado
    PlantillaCotizacionService.actualizar(
        plantilla,
        {"parametros": _parametros("SERVICIOS", requisitos={"cliente_registrado": False})},
    )
    guardada = Cotizacion.objects.get(uuid=cot["uuid"])
    assert guardada.plantilla_snapshot["parametros"]["requisitos"]["cliente_registrado"] is True


@pytest.mark.django_db
def test_iva_y_aiu_por_defecto_vienen_de_la_plantilla(api_admin, perfil):
    _nueva_plantilla(
        "PRODUCTOS",
        impuestos={"iva_defecto_pct": 5, "aiu_admin_defecto_pct": 10, "aiu_maximo_pct": 12},
    )
    # Sin AIU: con % AIU por defecto y sin la marca se deduciria AIU, que fija el IVA en 19
    cuerpo = _cuerpo(perfil, tipo_cotizacion="PRODUCTOS", aplica_aiu=False)
    r = api_admin.post(COTIZACIONES, cuerpo, format="json")
    assert r.status_code == 201, r.content
    assert Decimal(r.json()["iva_porcentaje"]) == 5
    assert Decimal(r.json()["porcentaje_aiu_admin"]) == 10
    # AIU total sobre el maximo -> rechazado
    r = api_admin.post(
        COTIZACIONES,
        _cuerpo(perfil, tipo_cotizacion="PRODUCTOS", porcentaje_aiu_utilidad="5"),
        format="json",
    )
    assert r.status_code in (400, 422) and "AIU" in str(r.json()), r.content


@pytest.mark.django_db
def test_iva_fijo_cuando_la_plantilla_no_lo_deja_editar(api_admin, perfil):
    _nueva_plantilla("SERVICIOS", impuestos={"iva_editable": False})
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, iva_porcentaje="5"), format="json")
    assert r.status_code in (400, 422) and "iva_porcentaje" in str(r.json()), r.content
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"iva_porcentaje": "0"}, format="json")
    assert r.status_code in (400, 422), r.content
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"tercero_documento": "123"}, format="json")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_utilidad_por_item_al_crear_y_por_la_api_de_items(api_admin, perfil):
    _nueva_plantilla("SERVICIOS", items={"utilidad_minima_pct": 10, "utilidad_maxima_pct": 40})
    item = {
        "tipo_item": "SERVICIO",
        "descripcion": "Mano de obra",
        "cantidad": 1,
        "costo_unitario": 100,
        "porcentaje_utilidad": 5,
    }
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, items=[item]), format="json")
    assert r.status_code in (400, 422) and "utilidad" in str(r.json()), r.content
    r = api_admin.post(
        COTIZACIONES, _cuerpo(perfil, items=[{**item, "porcentaje_utilidad": 20}]), format="json"
    )
    assert r.status_code == 201, r.content
    cot = Cotizacion.objects.get(uuid=r.json()["uuid"])
    nuevo = {**item, "cotizacion": cot.id}
    r = api_admin.post(ITEMS, {**nuevo, "porcentaje_utilidad": 50}, format="json")
    assert r.status_code in (400, 422) and "utilidad" in str(r.json()), r.content
    r = api_admin.post(ITEMS, {**nuevo, "porcentaje_utilidad": 20}, format="json")
    assert r.status_code == 201, r.content
    por_api = CotizacionItem.objects.filter(cotizacion=cot).count()
    assert por_api == 2  # el de la creacion y el de utilidad 20; el de 50 no entro


@pytest.mark.django_db
def test_cambiar_el_tipo_toma_la_plantilla_del_tipo_nuevo(api_admin, perfil):
    _nueva_plantilla("PRODUCTOS", requisitos={"sede": True})
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"tipo_cotizacion": "PRODUCTOS"}, format="json")
    assert r.status_code in (400, 422) and "sede" in str(r.json()), r.content
    from apps.empresa.models import Sede

    sede = Sede.objects.create(nombre="Sede cot gob")
    r = api_admin.patch(
        f"{COTIZACIONES}{uuid}/",
        {"tipo_cotizacion": "PRODUCTOS", "sede": str(sede.uuid)},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert Cotizacion.objects.get(uuid=uuid).plantilla_snapshot["ambito"] == "PRODUCTOS"


@pytest.mark.django_db
def test_cotizacion_anterior_a_las_plantillas_no_se_valida(api_admin, perfil):
    _nueva_plantilla("SERVICIOS", impuestos={"iva_editable": False})
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    uuid = r.json()["uuid"]
    Cotizacion.objects.filter(uuid=uuid).update(plantilla=None, plantilla_snapshot=None)
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"iva_porcentaje": "0"}, format="json")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_flujo_automatico_no_valida_pero_guarda_la_copia(perfil):
    _nueva_plantilla("MIXTO", requisitos={"cliente_registrado": True, "sede": True})
    cot = CotizacionService.crear_preforma({"configuracion": perfil.id})
    assert cot.plantilla.ambito == "MIXTO"
    assert cot.plantilla_snapshot["parametros"]["requisitos"]["sede"] is True


# ── Envio ──────────────────────────────────────────────────────────────────────────────────────


def test_exigencias_de_envio():
    reglas = ReglasCotizacion({"envio": {"exige_items": True, "valor_minimo": 1000}})

    class _Items:
        def __init__(self, hay):
            self.hay = hay

        def exists(self):
            return self.hay

    class _Cot:
        aplica_aiu = False

        def __init__(self, hay, total):
            self.items = _Items(hay)
            self.total_con_impuestos = total

    with pytest.raises(ValidationError) as exc:
        GobernanzaCotizacion.validar_envio(reglas, _Cot(False, Decimal("0")))
    assert "ítem" in str(exc.value.detail) and "mínimo" in str(exc.value.detail)
    with pytest.raises(ValidationError):
        GobernanzaCotizacion.validar_envio(reglas, _Cot(True, Decimal("500")))
    GobernanzaCotizacion.validar_envio(reglas, _Cot(True, Decimal("1500")))


@pytest.mark.django_db
def test_solicitar_aprobacion_exige_lo_de_la_plantilla(api_admin, perfil):
    _nueva_plantilla("SERVICIOS", envio={"exige_items": True})
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    uuid = r.json()["uuid"]
    r = api_admin.post(f"{COTIZACIONES}{uuid}/solicitar-aprobacion/", {}, format="json")
    assert r.status_code in (400, 422) and "plantilla" in str(r.json()), r.content


# ── API ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_api_crud_permisos_y_aplicable(api_admin, api_operador, api_visor):
    cuerpo = {
        "nombre": "API servicios",
        "ambito": "SERVICIOS",
        "parametros": {"envio": {"exige_items": True}},
    }
    assert api_operador.post(PLANTILLAS, cuerpo, format="json").status_code == 403
    assert api_visor.get(PLANTILLAS).status_code == 200

    r = api_admin.post(PLANTILLAS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{PLANTILLAS}{uuid}/", {"descripcion": "motivo"}, format="json")
    assert r.status_code == 200 and r.json()["descripcion"] == "motivo", r.content
    assert api_admin.post(f"{PLANTILLAS}{uuid}/activar/", {}, format="json").status_code == 200

    r = api_operador.get(PLANTILLAS + "aplicable/", {"tipo": "SERVICIOS"})
    assert r.status_code == 200
    assert r.json()["parametros"]["envio"]["exige_items"] is True
    r = api_operador.get(PLANTILLAS + "esquema/")
    assert r.status_code == 200 and r.json()["esquema"]
