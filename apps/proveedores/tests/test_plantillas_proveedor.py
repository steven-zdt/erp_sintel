"""
Plantillas de gobernanza de proveedor: una vigente por tipo de persona (NATURAL / JURIDICA) que fija
que debe traer el proveedor, que documentos y regimenes admite, que retenciones puede declarar y el
plazo de pago maximo. Cada proveedor guarda una copia de las reglas con las que se creo.
"""

import copy

import pytest
from rest_framework.exceptions import ValidationError

from apps.proveedores.models import PlantillaProveedor, Proveedor
from apps.proveedores.services.business_service import ProveedorBusinessService
from apps.proveedores.services.plantilla_parametros import (
    ReglasProveedor,
    parametros_defecto,
    validar_parametros,
)
from apps.proveedores.services.plantilla_service import PlantillaProveedorService, resolver

PROVEEDORES = "/api/v1/proveedores/"
PLANTILLAS = "/api/v1/proveedores/plantillas/"
REPRESENTANTE = {
    "tipo_documento": "CC",
    "numero_documento": "52000111",
    "nombre_completo": "Ana Representante",
}


def _payload(documento, persona="NATURAL", **extra):
    base = {
        "tipo_persona": persona,
        "tipo_documento": "NIT" if persona == "JURIDICA" else "CC",
        "numero_documento": documento,
        "razon_social": "Proveedor Gobernanza",
        "regimen_tributario": "ORDINARIO",
        "tipos_suministro": ["MATERIALES"],
        "activo": True,
    }
    if persona == "JURIDICA":
        base["representante"] = REPRESENTANTE
    return {**base, **extra}


def _parametros(ambito, **cambios):
    p = copy.deepcopy(PlantillaProveedor.objects.get(ambito=ambito, activa=True).parametros)
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaProveedorService.crear(
        nombre=f"Prueba {ambito}", ambito=ambito, parametros=_parametros(ambito, **cambios)
    )
    return PlantillaProveedorService.activar(plantilla)


# ── Esquema y valores por defecto ──────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_tipo_de_persona():
    ambitos = set(PlantillaProveedor.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {"GENERAL", "NATURAL", "JURIDICA"}


def test_defecto_es_el_comportamiento_previo():
    natural = parametros_defecto("NATURAL")
    # Unico requisito activo por defecto: que suministra el proveedor (decision del usuario 2026-12-06).
    assert [k for k, v in natural["requisitos"].items() if v] == ["tipos_suministro"]
    assert all(natural["documento"].values()) and all(natural["tributario"].values())
    assert natural["comercial"]["plazo_pago_max_dias"] == 0
    assert parametros_defecto("JURIDICA")["requisitos"]["representante"] is True


def test_validar_parametros_rechaza_lo_invalido():
    for malo in (
        {"inventada": {"x": 1}},
        {"requisitos": {"no_existe": True}},
        {"requisitos": {"email_contacto": "si"}},
        {"retenciones": {"retefuente_max_pct": 150}},
        {"comercial": {"plazo_pago_max_dias": -1}},
        {"comercial": {"plazo_pago_max_dias": "abc"}},
        {"documento": [1]},
        "texto",
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros({"comercial": {"plazo_pago_max_dias": 45}})["comercial"] == {
        "plazo_pago_max_dias": 45
    }


def test_reglas_proveedor_lectores_tipados():
    reglas = ReglasProveedor({"retenciones": {"retefuente_max_pct": 3.5}})
    assert str(reglas.dec("retenciones", "retefuente_max_pct")) == "3.5"
    assert reglas.flag("documento", "nit") is True


# ── Resolver y servicio ────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_del_tipo_y_cae_a_la_general():
    plantilla, _ = resolver("JURIDICA")
    assert plantilla.ambito == "JURIDICA"
    PlantillaProveedor.objects.filter(ambito="JURIDICA").update(activa=False)
    plantilla, _ = resolver("JURIDICA")
    assert plantilla.ambito == "GENERAL"
    PlantillaProveedor.objects.all().update(activa=False)
    plantilla, reglas = resolver("JURIDICA")
    assert plantilla is None
    assert reglas.flag("requisitos", "representante")  # regla previa a las plantillas


@pytest.mark.django_db
def test_duplicar_y_activar():
    vigente = PlantillaProveedor.objects.get(ambito="NATURAL", activa=True)
    copia = PlantillaProveedorService.duplicar(vigente)
    assert (copia.version, copia.activa) == (vigente.version + 1, False)
    PlantillaProveedorService.activar(copia)
    vigente.refresh_from_db()
    assert not vigente.activa
    assert PlantillaProveedor.objects.filter(ambito="NATURAL", activa=True).count() == 1
    with pytest.raises(ValidationError):
        PlantillaProveedorService.actualizar(copia, {"ambito": "JURIDICA"})


# ── Creacion de proveedores bajo la plantilla ──────────────────────────────────────────────────


@pytest.mark.django_db
def test_proveedor_nace_con_plantilla_y_copia(api_admin):
    resp = api_admin.post(PROVEEDORES, _payload("820000001"), format="json")
    assert resp.status_code == 201, resp.content
    proveedor = Proveedor.objects.get(numero_documento="820000001")
    assert proveedor.plantilla.ambito == "NATURAL"
    assert proveedor.plantilla_snapshot["ambito"] == "NATURAL"
    assert resp.json()["plantilla_snapshot"]["nombre"] == proveedor.plantilla.nombre


@pytest.mark.django_db
def test_juridica_exige_representante_por_la_plantilla(api_admin):
    cuerpo = _payload("820000002", "JURIDICA")
    del cuerpo["representante"]
    resp = api_admin.post(PROVEEDORES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "representante" in resp.json()
    # Si la plantilla de personas juridicas no lo exige, se crea sin representante.
    _nueva_plantilla("JURIDICA", requisitos={"representante": False})
    resp = api_admin.post(PROVEEDORES, cuerpo, format="json")
    assert resp.status_code == 201, resp.content
    assert Proveedor.objects.get(numero_documento="820000002").representantes.count() == 0


@pytest.mark.django_db
def test_requisitos_de_datos_obligatorios(api_admin):
    _nueva_plantilla("NATURAL", requisitos={"email_contacto": True, "telefono_contacto": True})
    resp = api_admin.post(PROVEEDORES, _payload("820000003"), format="json")
    assert resp.status_code == 400
    assert {"email_contacto", "telefono_contacto"} <= set(resp.json())
    resp = api_admin.post(
        PROVEEDORES,
        _payload("820000003", email_contacto="a@b.co", telefono_contacto="3001234567"),
        format="json",
    )
    assert resp.status_code == 201, resp.content


@pytest.mark.django_db
def test_cuenta_bancaria_obligatoria(api_admin):
    _nueva_plantilla("NATURAL", requisitos={"cuenta_bancaria": True})
    resp = api_admin.post(PROVEEDORES, _payload("820000004"), format="json")
    assert resp.status_code == 400
    assert "numero_cuenta" in resp.json()
    resp = api_admin.post(
        PROVEEDORES,
        _payload("820000004", banco="Bancolombia", tipo_cuenta="AHORROS", numero_cuenta="123456"),
        format="json",
    )
    assert resp.status_code == 201, resp.content


@pytest.mark.django_db
def test_documento_no_admitido_por_el_tipo_de_persona(api_admin):
    cuerpo = _payload("820000005", "JURIDICA", tipo_documento="CC")
    resp = api_admin.post(PROVEEDORES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "tipo_documento" in resp.json()
    cuerpo["tipo_documento"] = "NIT"
    assert api_admin.post(PROVEEDORES, cuerpo, format="json").status_code == 201


@pytest.mark.django_db
def test_regimen_no_admitido(api_admin):
    _nueva_plantilla("NATURAL", tributario={"simple": False})
    resp = api_admin.post(
        PROVEEDORES, _payload("820000006", regimen_tributario="SIMPLE"), format="json"
    )
    assert resp.status_code == 400
    assert "regimen_tributario" in resp.json()


@pytest.mark.django_db
def test_retenciones_por_encima_del_maximo_o_retenedor_no_permitido(api_admin):
    _nueva_plantilla("NATURAL", retenciones={"retefuente_max_pct": 3})
    cuerpo = _payload(
        "820000007", es_retenedor=True, aplica_retefuente=True, retefuente_porcentaje="4.00"
    )
    resp = api_admin.post(PROVEEDORES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "retefuente_porcentaje" in resp.json()
    cuerpo["retefuente_porcentaje"] = "3.00"
    assert api_admin.post(PROVEEDORES, cuerpo, format="json").status_code == 201

    _nueva_plantilla("NATURAL", retenciones={"retenedor_permitido": False})
    resp = api_admin.post(PROVEEDORES, _payload("820000008", es_retenedor=True), format="json")
    assert resp.status_code == 400
    assert "es_retenedor" in resp.json()


@pytest.mark.django_db
def test_plazo_de_pago_maximo(api_admin):
    _nueva_plantilla("NATURAL", comercial={"plazo_pago_max_dias": 45})
    resp = api_admin.post(PROVEEDORES, _payload("820000009", plazo_pago_dias=60), format="json")
    assert resp.status_code == 400
    assert "plazo_pago_dias" in resp.json()
    assert (
        api_admin.post(PROVEEDORES, _payload("820000009", plazo_pago_dias=45), format="json")
    ).status_code == 201


@pytest.mark.django_db
def test_plantilla_explicita_por_uuid(api_admin):
    otra = _nueva_plantilla("GENERAL", requisitos={"ciudad": True})
    cuerpo = _payload("820000010", plantilla_uuid=str(otra.uuid))
    resp = api_admin.post(PROVEEDORES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "ciudad" in resp.json()
    cuerpo["plantilla_uuid"] = "no-es-un-uuid"
    assert api_admin.post(PROVEEDORES, cuerpo, format="json").status_code == 400


# ── Edicion: rige la copia, no la plantilla actual ─────────────────────────────────────────────


@pytest.mark.django_db
def test_editar_la_plantilla_no_cambia_proveedores_hechos(api_admin):
    api_admin.post(PROVEEDORES, _payload("820000011"), format="json")
    proveedor = Proveedor.objects.get(numero_documento="820000011")
    copia_antes = copy.deepcopy(proveedor.plantilla_snapshot)
    _nueva_plantilla("NATURAL", requisitos={"email_contacto": True})
    resp = api_admin.patch(
        f"{PROVEEDORES}{proveedor.uuid}/", {"telefono_contacto": "3001112233"}, format="json"
    )
    assert resp.status_code == 200, resp.content  # su copia no exige correo
    proveedor.refresh_from_db()
    assert proveedor.plantilla_snapshot == copia_antes


@pytest.mark.django_db
def test_editar_valida_bajo_la_copia_del_proveedor(api_admin):
    _nueva_plantilla("NATURAL", requisitos={"email_contacto": True})
    api_admin.post(PROVEEDORES, _payload("820000012", email_contacto="x@y.co"), format="json")
    proveedor = Proveedor.objects.get(numero_documento="820000012")
    resp = api_admin.patch(f"{PROVEEDORES}{proveedor.uuid}/", {"email_contacto": ""}, format="json")
    assert resp.status_code == 400
    assert "email_contacto" in resp.json()


@pytest.mark.django_db
def test_cambiar_el_tipo_de_persona_toma_la_plantilla_del_tipo_nuevo(api_admin):
    api_admin.post(PROVEEDORES, _payload("820000013"), format="json")
    proveedor = Proveedor.objects.get(numero_documento="820000013")
    resp = api_admin.patch(
        f"{PROVEEDORES}{proveedor.uuid}/",
        {"tipo_persona": "JURIDICA", "tipo_documento": "NIT"},
        format="json",
    )
    assert resp.status_code == 200, resp.content
    proveedor.refresh_from_db()
    assert proveedor.plantilla.ambito == "JURIDICA"
    assert proveedor.plantilla_snapshot["ambito"] == "JURIDICA"


@pytest.mark.django_db
def test_proveedor_historico_sin_copia_no_se_valida(api_admin):
    historico = Proveedor.objects.create(
        **{
            k: v
            for k, v in _payload("820000014", "JURIDICA", tipo_documento="CC").items()
            if k != "representante"
        }
    )
    assert historico.plantilla_snapshot is None
    resp = api_admin.patch(
        f"{PROVEEDORES}{historico.uuid}/", {"telefono_contacto": "3000000000"}, format="json"
    )
    assert resp.status_code == 200, resp.content


@pytest.mark.django_db
def test_flujos_automaticos_guardan_plantilla_sin_validar():
    proveedor = ProveedorBusinessService().crear_proveedor(
        {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "CC",
            "numero_documento": "820000015",
            "razon_social": "Automatico",
        },
        exigir_representante=False,
    )
    assert proveedor.plantilla.ambito == "JURIDICA"
    assert proveedor.plantilla_snapshot["ambito"] == "JURIDICA"


# ── API de plantillas ──────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_api_lista_esquema_y_aplicable(api_admin):
    lista = api_admin.get(PLANTILLAS).json()
    assert {p["ambito"] for p in lista} == {"GENERAL", "NATURAL", "JURIDICA"}
    assert all("proveedores_count" in p for p in lista)
    esquema = api_admin.get(PLANTILLAS + "esquema/").json()
    assert [a[0] for a in esquema["ambitos"]] == ["GENERAL", "NATURAL", "JURIDICA"]
    aplicable = api_admin.get(PLANTILLAS + "aplicable/?tipo_persona=JURIDICA").json()
    assert aplicable["plantilla"]["nombre"]
    assert aplicable["parametros"]["requisitos"]["representante"] is True


@pytest.mark.django_db
def test_api_crud_duplicar_activar_y_eliminar(api_admin):
    resp = api_admin.post(
        PLANTILLAS,
        {
            "nombre": "Natural estricta",
            "ambito": "NATURAL",
            "parametros": {"requisitos": {"email_contacto": True}},
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    uuid = resp.json()["uuid"]
    assert resp.json()["activa"] is False
    assert api_admin.post(f"{PLANTILLAS}{uuid}/activar/").status_code == 200
    resp = api_admin.post(
        f"{PLANTILLAS}{uuid}/duplicar/", {"nombre": "Natural estricta"}, format="json"
    )
    assert resp.status_code == 201 and resp.json()["version"] == 2
    nueva = resp.json()["uuid"]
    resp = api_admin.patch(
        f"{PLANTILLAS}{nueva}/", {"parametros": {"documento": {"pa": False}}}, format="json"
    )
    assert resp.status_code == 200 and resp.json()["parametros"]["documento"]["pa"] is False
    assert (
        api_admin.patch(
            f"{PLANTILLAS}{nueva}/", {"parametros": {"requisitos": {"x": 1}}}, format="json"
        ).status_code
        == 400
    )
    previa = api_admin.get(f"{PLANTILLAS}{uuid}/vista-previa-eliminacion/")
    assert previa.status_code == 200 and "vigente" in " ".join(previa.json()["avisos"])
    assert api_admin.delete(f"{PLANTILLAS}{uuid}/").status_code == 200  # tambien la vigente
    assert api_admin.delete(f"{PLANTILLAS}{nueva}/").status_code == 200


@pytest.mark.django_db
def test_permisos_de_escritura_solo_admin(api_operador, api_visor):
    cuerpo = {"nombre": "Intento", "ambito": "NATURAL"}
    for api in (api_operador, api_visor):
        assert api.get(PLANTILLAS).status_code == 200
        assert api.post(PLANTILLAS, cuerpo, format="json").status_code == 403
