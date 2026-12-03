"""
Plantillas de gobernanza de cliente: una vigente por tipo de persona (NATURAL / JURIDICA) que fija
que debe traer el cliente, que documentos y regimenes admite y que retenciones puede declarar. Cada
cliente guarda una copia de las reglas con las que se creo.
"""

import copy

import pytest

from apps.clientes.models import Cliente, PlantillaCliente
from apps.clientes.services.plantilla_parametros import (
    ReglasCliente,
    parametros_defecto,
    validar_parametros,
)
from apps.clientes.services.plantilla_service import PlantillaClienteService, resolver
from apps.core.eliminacion import eliminar_en_cascada

CLIENTES = "/api/v1/clientes/"
PLANTILLAS = "/api/v1/clientes/plantillas/"
REPRESENTANTE = [
    {
        "nombre_completo": "Ana Representante",
        "email": "ana@example.com",
        "es_representante_legal": True,
    }
]


def _payload(documento, persona="NATURAL", **extra):
    base = {
        "tipo_persona": persona,
        "tipo_documento": "NIT" if persona == "JURIDICA" else "CC",
        "numero_documento": documento,
        "razon_social": "Cliente Gobernanza",
        "regimen_tributario": "ORDINARIO",
        "activo": True,
    }
    return {**base, **extra}


def _parametros(ambito, **cambios):
    """Parametros de la plantilla sembrada del ambito con los cambios por seccion."""
    p = copy.deepcopy(PlantillaCliente.objects.get(ambito=ambito, activa=True).parametros)
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaClienteService.crear(
        nombre=f"Prueba {ambito}",
        ambito=ambito,
        parametros=_parametros(ambito, **cambios),
    )
    return PlantillaClienteService.activar(plantilla)


# ── Esquema y valores por defecto ──────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_tipo_de_persona():
    ambitos = set(PlantillaCliente.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {"GENERAL", "NATURAL", "JURIDICA"}


def test_defecto_es_el_comportamiento_previo():
    natural = parametros_defecto("NATURAL")
    assert not any(natural["requisitos"].values())
    assert all(natural["documento"].values()) and all(natural["tributario"].values())
    assert parametros_defecto("JURIDICA")["requisitos"]["representante_legal"] is True


def test_validar_parametros_rechaza_lo_invalido():
    from rest_framework.exceptions import ValidationError

    for malo in (
        {"inventada": {"x": 1}},
        {"requisitos": {"no_existe": True}},
        {"requisitos": {"email": "si"}},
        {"retenciones": {"retefuente_max_pct": 150}},
        {"retenciones": {"retefuente_max_pct": "abc"}},
        {"documento": [1]},
        "texto",
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros({"requisitos": {"email": True}})["requisitos"]["email"] is True


def test_reglas_cliente_lectores_tipados():
    reglas = ReglasCliente({"retenciones": {"retefuente_max_pct": 3.5}})
    assert str(reglas.dec("retenciones", "retefuente_max_pct")) == "3.5"
    assert reglas.flag("documento", "nit") is True


# ── Resolver y servicio ────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_del_tipo_y_cae_a_la_general():
    plantilla, _ = resolver("JURIDICA")
    assert plantilla.ambito == "JURIDICA"
    PlantillaCliente.objects.filter(ambito="JURIDICA").update(activa=False)
    plantilla, _ = resolver("JURIDICA")
    assert plantilla.ambito == "GENERAL"
    PlantillaCliente.objects.all().update(activa=False)
    plantilla, reglas = resolver("JURIDICA")
    assert plantilla is None
    assert reglas.flag("requisitos", "representante_legal")  # regla previa a las plantillas


@pytest.mark.django_db
def test_duplicar_crea_version_inactiva_y_activar_desactiva_la_anterior():
    vigente = PlantillaCliente.objects.get(ambito="NATURAL", activa=True)
    copia = PlantillaClienteService.duplicar(vigente)
    assert (copia.version, copia.activa) == (vigente.version + 1, False)
    PlantillaClienteService.activar(copia)
    vigente.refresh_from_db()
    assert not vigente.activa
    assert PlantillaCliente.objects.filter(ambito="NATURAL", activa=True).count() == 1


@pytest.mark.django_db
def test_la_vigente_se_elimina_con_aviso():
    vigente = PlantillaCliente.objects.get(ambito="NATURAL", activa=True)
    resumen = eliminar_en_cascada(vigente)
    assert any("vigente" in a for a in resumen["avisos"]), resumen
    assert not PlantillaCliente.objects.filter(pk=vigente.pk).exists()


@pytest.mark.django_db
def test_ambito_de_plantilla_activa_no_cambia():
    from rest_framework.exceptions import ValidationError

    vigente = PlantillaCliente.objects.get(ambito="NATURAL", activa=True)
    with pytest.raises(ValidationError):
        PlantillaClienteService.actualizar(vigente, {"ambito": "JURIDICA"})


# ── Creacion de clientes bajo la plantilla ─────────────────────────────────────────────────────


@pytest.mark.django_db
def test_cliente_nace_con_plantilla_y_copia(api_admin):
    resp = api_admin.post(CLIENTES, _payload("810000001"), format="json")
    assert resp.status_code == 201, resp.content
    cliente = Cliente.objects.get(numero_documento="810000001")
    assert cliente.plantilla.ambito == "NATURAL"
    assert cliente.plantilla_snapshot["ambito"] == "NATURAL"
    assert resp.json()["plantilla_snapshot"]["nombre"] == cliente.plantilla.nombre


@pytest.mark.django_db
def test_juridica_exige_representante_por_la_plantilla(api_admin):
    resp = api_admin.post(CLIENTES, _payload("810000002", "JURIDICA"), format="json")
    assert resp.status_code == 400
    assert "representante_legal" in resp.json()
    # Si la plantilla de personas juridicas no lo exige, se crea sin representante.
    _nueva_plantilla("JURIDICA", requisitos={"representante_legal": False})
    resp = api_admin.post(CLIENTES, _payload("810000002", "JURIDICA"), format="json")
    assert resp.status_code == 201, resp.content


@pytest.mark.django_db
def test_requisitos_de_datos_obligatorios(api_admin):
    _nueva_plantilla("NATURAL", requisitos={"email": True, "telefono": True})
    resp = api_admin.post(CLIENTES, _payload("810000003"), format="json")
    assert resp.status_code == 400
    assert {"email", "telefono"} <= set(resp.json())
    resp = api_admin.post(
        CLIENTES,
        _payload("810000003", email="a@b.co", telefono="3001234567"),
        format="json",
    )
    assert resp.status_code == 201, resp.content


@pytest.mark.django_db
def test_requisitos_de_contacto_comercial_y_cuenta(api_admin):
    _nueva_plantilla("NATURAL", requisitos={"contacto_comercial": True, "cuenta_bancaria": True})
    resp = api_admin.post(CLIENTES, _payload("810000004"), format="json")
    assert resp.status_code == 400
    assert {"contacto_comercial", "cuenta_bancaria"} <= set(resp.json())
    assert not Cliente.objects.filter(numero_documento="810000004").exists()  # todo se revierte
    resp = api_admin.post(
        CLIENTES,
        _payload(
            "810000004",
            contactos=[
                {
                    "nombre_completo": "Comercial Uno",
                    "email": "c@example.com",
                    "es_contacto_comercial": True,
                }
            ],
            cuentas_bancarias=[
                {
                    "banco": "Bancolombia",
                    "tipo_cuenta": "AHORROS",
                    "numero_cuenta": "123456789",
                    "titular": "Cliente",
                }
            ],
        ),
        format="json",
    )
    assert resp.status_code == 201, resp.content


@pytest.mark.django_db
def test_documento_no_admitido_por_el_tipo_de_persona(api_admin):
    payload = _payload("810000005", "JURIDICA", contactos=REPRESENTANTE, tipo_documento="CC")
    resp = api_admin.post(CLIENTES, payload, format="json")
    assert resp.status_code == 400
    assert "tipo_documento" in resp.json()
    payload["tipo_documento"] = "NIT"
    assert api_admin.post(CLIENTES, payload, format="json").status_code == 201


@pytest.mark.django_db
def test_regimen_no_admitido(api_admin):
    _nueva_plantilla("NATURAL", tributario={"simple": False})
    resp = api_admin.post(
        CLIENTES, _payload("810000006", regimen_tributario="SIMPLE"), format="json"
    )
    assert resp.status_code == 400
    assert "regimen_tributario" in resp.json()


@pytest.mark.django_db
def test_retenciones_por_encima_del_maximo_o_retenedor_no_permitido(api_admin):
    _nueva_plantilla("NATURAL", retenciones={"retefuente_max_pct": 3})
    cuerpo = _payload(
        "810000007",
        es_retenedor=True,
        aplica_retefuente=True,
        retefuente_porcentaje="4.00",
    )
    resp = api_admin.post(CLIENTES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "retefuente_porcentaje" in resp.json()
    cuerpo["retefuente_porcentaje"] = "3.00"
    assert api_admin.post(CLIENTES, cuerpo, format="json").status_code == 201

    _nueva_plantilla("NATURAL", retenciones={"retenedor_permitido": False})
    cuerpo = _payload("810000008", es_retenedor=True)
    resp = api_admin.post(CLIENTES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "es_retenedor" in resp.json()


@pytest.mark.django_db
def test_plantilla_explicita_por_uuid(api_admin):
    otra = _nueva_plantilla("GENERAL", requisitos={"ciudad": True})
    cuerpo = _payload("810000009", plantilla_uuid=str(otra.uuid))
    resp = api_admin.post(CLIENTES, cuerpo, format="json")
    assert resp.status_code == 400
    assert "ciudad" in resp.json()
    cuerpo["plantilla_uuid"] = "no-es-un-uuid"
    assert api_admin.post(CLIENTES, cuerpo, format="json").status_code == 400


# ── Edicion: rige la copia, no la plantilla actual ─────────────────────────────────────────────


@pytest.mark.django_db
def test_editar_la_plantilla_no_cambia_clientes_hechos(api_admin):
    api_admin.post(CLIENTES, _payload("810000010"), format="json")
    cliente = Cliente.objects.get(numero_documento="810000010")
    copia_antes = copy.deepcopy(cliente.plantilla_snapshot)
    _nueva_plantilla("NATURAL", requisitos={"email": True})
    resp = api_admin.patch(f"{CLIENTES}{cliente.uuid}/", {"telefono": "3001112233"}, format="json")
    assert resp.status_code == 200, resp.content  # su copia no exige correo
    cliente.refresh_from_db()
    assert cliente.plantilla_snapshot == copia_antes


@pytest.mark.django_db
def test_editar_valida_bajo_la_copia_del_cliente(api_admin):
    _nueva_plantilla("NATURAL", requisitos={"email": True})
    api_admin.post(CLIENTES, _payload("810000011", email="x@y.co"), format="json")
    cliente = Cliente.objects.get(numero_documento="810000011")
    resp = api_admin.patch(f"{CLIENTES}{cliente.uuid}/", {"email": ""}, format="json")
    assert resp.status_code == 400
    assert "email" in resp.json()


@pytest.mark.django_db
def test_cambiar_el_tipo_de_persona_toma_la_plantilla_del_tipo_nuevo(api_admin):
    api_admin.post(CLIENTES, _payload("810000012"), format="json")
    cliente = Cliente.objects.get(numero_documento="810000012")
    resp = api_admin.patch(
        f"{CLIENTES}{cliente.uuid}/",
        {"tipo_persona": "JURIDICA", "tipo_documento": "NIT", "contactos": REPRESENTANTE},
        format="json",
    )
    assert resp.status_code == 200, resp.content
    cliente.refresh_from_db()
    assert cliente.plantilla.ambito == "JURIDICA"
    assert cliente.plantilla_snapshot["ambito"] == "JURIDICA"


@pytest.mark.django_db
def test_cliente_historico_sin_copia_solo_conserva_la_regla_del_representante(api_admin):
    historico = Cliente.objects.create(**_payload("810000013", "JURIDICA", tipo_documento="CC"))
    assert historico.plantilla_snapshot is None
    resp = api_admin.patch(
        f"{CLIENTES}{historico.uuid}/", {"telefono": "3000000000"}, format="json"
    )
    assert resp.status_code == 200, resp.content  # no se valida el documento CC
    resp = api_admin.patch(f"{CLIENTES}{historico.uuid}/", {"contactos": []}, format="json")
    assert resp.status_code == 400
    assert "representante_legal" in resp.json()


@pytest.mark.django_db
def test_flujos_automaticos_guardan_plantilla_sin_validar():
    from apps.clientes.services.business_service import ClienteBusinessService

    cliente, creado = ClienteBusinessService().registrar_cliente_completo(
        _payload("810000014", "JURIDICA", tipo_documento="CC")
    )
    assert creado and cliente.plantilla.ambito == "JURIDICA"


# ── API de plantillas ──────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_api_lista_esquema_y_aplicable(api_admin):
    lista = api_admin.get(PLANTILLAS).json()
    assert {p["ambito"] for p in lista} == {"GENERAL", "NATURAL", "JURIDICA"}
    assert all("clientes_count" in p for p in lista)
    esquema = api_admin.get(PLANTILLAS + "esquema/").json()
    assert [a[0] for a in esquema["ambitos"]] == ["GENERAL", "NATURAL", "JURIDICA"]
    aplicable = api_admin.get(PLANTILLAS + "aplicable/?tipo_persona=JURIDICA").json()
    assert aplicable["plantilla"]["nombre"]
    assert aplicable["parametros"]["requisitos"]["representante_legal"] is True


@pytest.mark.django_db
def test_api_crud_duplicar_activar_y_eliminar(api_admin):
    resp = api_admin.post(
        PLANTILLAS,
        {
            "nombre": "Natural estricta",
            "ambito": "NATURAL",
            "parametros": {"requisitos": {"email": True}},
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
    assert api_admin.delete(f"{PLANTILLAS}{uuid}/").status_code == 200  # la vigente tambien
    assert api_admin.delete(f"{PLANTILLAS}{nueva}/").status_code == 200


@pytest.mark.django_db
def test_permisos_de_escritura_solo_admin(api_operador, api_visor):
    cuerpo = {"nombre": "Intento", "ambito": "NATURAL"}
    for api in (api_operador, api_visor):
        assert api.get(PLANTILLAS).status_code == 200
        assert api.post(PLANTILLAS, cuerpo, format="json").status_code == 403


@pytest.mark.django_db
def test_formulario_de_cliente_muestra_el_resumen_de_reglas(admin_user, client):
    client.force_login(admin_user)
    html = client.get("/api/v1/clientes/render-offcanvas/crear/").content.decode()
    assert 'id="cliente-reglas-tipo"' in html
