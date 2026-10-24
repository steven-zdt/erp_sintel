"""POST /api/v1/clientes/desde-rut/: crear/actualizar clientes con el resultado normalizado del RUT."""

import copy
import json
from pathlib import Path

import pytest

from apps.clientes.models import Cliente

URL = "/api/v1/clientes/desde-rut/"
POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.fixture
def rut():
    return json.loads(POC.read_text(encoding="utf-8"))


def _post(api, rut, **extra):
    return api.post(URL, {"datos": rut, **extra}, format="json")


@pytest.mark.django_db
def test_crea_cliente_con_los_datos_del_rut(api_admin, rut):
    r = _post(api_admin, rut)
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    assert cuerpo["creado"] is True and cuerpo["numero_documento"] == "901123299"
    assert cuerpo["regimen_tributario"] == "SIMPLE" and cuerpo["ciiu_principal"] == "8020"

    c = Cliente.objects.get(uuid=cuerpo["uuid"])
    assert c.tipo_documento == "NIT" and c.tipo_persona == "JURIDICA"
    assert c.razon_social == "SINTEL TECNOLOGY SAS" and c.nombre_comercial == "SINTEL TECNOLOGY SAS"
    assert c.email == "facturacionsintelsas@gmail.com" and c.telefono == "3196561797"
    assert c.es_retenedor is True and c.rut_verificado_en is not None
    assert c.datos_rut["identificacion"]["dv"] == 1
    assert len(c.datos_rut["responsabilidades"]) == 8


@pytest.mark.django_db
def test_agrega_el_representante_legal_como_contacto(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    contacto = Cliente.objects.get(uuid=uuid).contactos.get()
    assert contacto.es_representante_legal and contacto.is_principal
    assert contacto.nombre_completo == "Christian Steven Dominguez Torres"
    assert contacto.cargo == "Representante legal"
    assert (
        contacto.email == "facturacionsintelsas@gmail.com"
    )  # el RUT no trae correo del representante


@pytest.mark.django_db
def test_sin_representante_si_se_pide(api_admin, rut):
    uuid = _post(api_admin, rut, crear_representante=False).json()["uuid"]
    assert Cliente.objects.get(uuid=uuid).contactos.count() == 0


@pytest.mark.django_db
def test_si_ya_existe_responde_409_con_el_uuid(api_admin, rut):
    primero = _post(api_admin, rut).json()["uuid"]
    r = _post(api_admin, rut)
    assert r.status_code == 409
    assert r.json()["codigo"] == "cliente_existente" and r.json()["uuid"] == primero
    assert Cliente.objects.filter(numero_documento="901123299").count() == 1


@pytest.mark.django_db
def test_detecta_el_cliente_existente_guardado_con_dv(api_admin, rut):
    Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="901123299-1",
        razon_social="Antiguo",
        regimen_tributario="ORDINARIO",
    )
    assert _post(api_admin, rut).status_code == 409


@pytest.mark.django_db
def test_sobrescribir_actualiza_sin_tocar_contactos_ni_otros_campos(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    c = Cliente.objects.get(uuid=uuid)
    c.observaciones = "nota del usuario"
    c.save()
    nuevo = copy.deepcopy(rut)
    nuevo["ubicacion"]["telefono_1"] = "3000000000"
    r = _post(api_admin, nuevo, sobrescribir=True)
    assert r.status_code == 200 and r.json()["creado"] is False and r.json()["uuid"] == uuid
    c.refresh_from_db()
    assert c.telefono == "3000000000" and c.observaciones == "nota del usuario"
    assert c.contactos.count() == 1


@pytest.mark.django_db
def test_ajustes_del_usuario(api_admin, rut):
    r = _post(
        api_admin, rut, ajustes={"nombre_comercial": "Sintel", "regimen_tributario": "ORDINARIO"}
    )
    assert r.status_code == 201
    c = Cliente.objects.get(uuid=r.json()["uuid"])
    assert c.nombre_comercial == "Sintel" and c.regimen_tributario == "ORDINARIO"
    assert _post(api_admin, rut, ajustes={"activo": False}).status_code == 422  # campo no ajustable
    assert _post(api_admin, rut, ajustes={"regimen_tributario": "X"}).status_code == 422


@pytest.mark.django_db
def test_rut_invalido_da_422(api_admin, rut):
    malo = copy.deepcopy(rut)
    malo["identificacion"]["dv"] = 5
    r = _post(api_admin, malo)
    assert r.status_code == 422 and "DV" in json.dumps(r.json())
    assert not Cliente.objects.filter(numero_documento="901123299").exists()
    assert api_admin.post(URL, {}, format="json").status_code in (400, 422)  # falta `datos`


@pytest.mark.django_db
def test_solo_admin_crea(api_operador, api_visor, rut):
    assert _post(api_operador, rut).status_code == 403
    assert _post(api_visor, rut).status_code == 403


@pytest.mark.django_db
def test_el_detalle_expone_los_datos_del_rut_en_solo_lectura(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    detalle = api_admin.get(f"/api/v1/clientes/{uuid}/").json()
    assert (
        detalle["ciiu_principal"] == "8020"
        and detalle["datos_rut"]["identificacion"]["nit"] == "901123299"
    )
    r = api_admin.patch(
        f"/api/v1/clientes/{uuid}/", {"ciiu_principal": "1111", "datos_rut": {}}, format="json"
    )
    assert r.status_code == 200
    assert Cliente.objects.get(uuid=uuid).ciiu_principal == "8020"  # PATCH no puede escribirlos
