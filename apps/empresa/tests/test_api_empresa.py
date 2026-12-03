"""API de Empresa (singleton), Sede y Area."""

import pytest

from apps.empresa.models import Area, Empresa, Sede
from apps.empresa.services import EmpresaNotConfiguredError, get_empresa_emisor_data
from apps.empresa.services.business_service import asegurar_estructura_organizacional_inicial

pytestmark = pytest.mark.django_db

URL_EMPRESAS = "/api/v1/empresas/"
URL_MI_EMPRESA = "/api/v1/empresas/mi-empresa/"
URL_SEDES = "/api/v1/empresas/sedes/"
URL_AREAS = "/api/v1/empresas/areas/"


def test_anonimo_recibe_401(client):
    assert client.get(URL_EMPRESAS).status_code == 401


def test_mi_empresa_sin_configurar_retorna_204(api_visor):
    assert api_visor.get(URL_MI_EMPRESA).status_code == 204


def test_admin_crea_empresa_via_mi_empresa(api_admin):
    resp = api_admin.patch(
        URL_MI_EMPRESA,
        {"razon_social": "Nueva SAS", "nit": "901.234.567", "dv": "1"},
        format="json",
    )
    assert resp.status_code == 201, resp.json()
    assert resp.json()["nit"] == "901234567"
    assert Empresa.objects.count() == 1


def test_admin_actualiza_empresa_parcial(api_admin, empresa):
    resp = api_admin.patch(URL_MI_EMPRESA, {"telefono": "6011234567"}, format="json")
    assert resp.status_code == 200, resp.json()
    empresa.refresh_from_db()
    assert empresa.telefono == "6011234567"
    assert empresa.razon_social == "Sintel Pruebas SAS"


def test_post_con_empresa_existente_retorna_409(api_admin, empresa):
    resp = api_admin.post(URL_EMPRESAS, {"razon_social": "Otra", "nit": "900999999"}, format="json")
    assert resp.status_code == 409


def test_visor_y_operador_no_editan_empresa(api_visor, api_operador, empresa):
    for api in (api_visor, api_operador):
        assert api.patch(URL_MI_EMPRESA, {"telefono": "1"}, format="json").status_code == 403


def test_nit_invalido(api_admin):
    resp = api_admin.patch(URL_MI_EMPRESA, {"razon_social": "X", "nit": "12AB"}, format="json")
    assert resp.status_code == 400
    assert "nit" in resp.json()


def test_listado_y_header(api_visor, empresa):
    resp = api_visor.get(URL_EMPRESAS)
    assert resp.status_code == 200
    assert resp.json()["count"] == 1
    header = api_visor.get(URL_EMPRESAS + "current-header/").json()
    assert header["razon_social"] == empresa.razon_social


def test_emisor_data(empresa):
    data = get_empresa_emisor_data()
    assert data["nit_completo"] == "900123456-7"


def test_emisor_data_sin_empresa(db):
    with pytest.raises(EmpresaNotConfiguredError):
        get_empresa_emisor_data()


def test_crud_sede_por_uuid(api_admin):
    resp = api_admin.post(URL_SEDES, {"nombre": " Norte "}, format="json")
    assert resp.status_code == 201, resp.json()
    uuid = resp.json()["uuid"]
    assert resp.json()["nombre"] == "Norte"

    resp = api_admin.patch(f"{URL_SEDES}{uuid}/", {"telefono": "123"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["telefono"] == "123"

    assert api_admin.get(f"{URL_SEDES}{uuid}/").json()["nombre"] == "Norte"
    assert api_admin.delete(f"{URL_SEDES}{uuid}/").status_code == 200
    assert not Sede.objects.exists()


def test_sede_nombre_duplicado(api_admin):
    Sede.objects.create(nombre="Centro")
    resp = api_admin.post(URL_SEDES, {"nombre": "Centro"}, format="json")
    assert resp.status_code == 400
    assert "Ya existe" in resp.json()["error"]


def test_elimina_sede_con_sus_areas(api_admin):
    """Decision del usuario 2026-11-30: «eliminar» borra en cascada, tambien las areas de la sede."""
    sede = Sede.objects.create(nombre="Sede cascada")
    area = Area.objects.create(sede=sede, nombre="Area cascada")
    resp = api_admin.delete(f"{URL_SEDES}{sede.uuid}/")
    assert resp.status_code == 200, resp.content
    assert not Sede.objects.filter(pk=sede.pk).exists()
    assert not Area.objects.filter(pk=area.pk).exists()


def test_operador_no_crea_sede(api_operador):
    assert api_operador.post(URL_SEDES, {"nombre": "X"}, format="json").status_code == 403


def test_crud_area_con_sede_por_uuid(api_admin):
    sede = Sede.objects.create(nombre="Principal")
    payload = {"sede": str(sede.uuid), "nombre": "Ventas", "codigo_funcionamiento": "VEN"}
    resp = api_admin.post(URL_AREAS, payload, format="json")
    assert resp.status_code == 201, resp.json()
    uuid = resp.json()["uuid"]
    assert resp.json()["sede_nombre"] == "Principal"

    dup = api_admin.post(URL_AREAS, payload, format="json")
    assert dup.status_code == 400

    resp = api_admin.patch(f"{URL_AREAS}{uuid}/", {"nombre": "Comercial"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["codigo_funcionamiento"] == "VEN"

    listado = api_admin.get(URL_AREAS, {"sede_uuid": str(sede.uuid)}).json()
    assert listado["count"] == 1
    assert api_admin.delete(f"{URL_AREAS}{uuid}/").status_code == 200
    assert not Area.objects.exists()


def test_estructura_inicial_idempotente(db):
    asegurar_estructura_organizacional_inicial()
    asegurar_estructura_organizacional_inicial()
    assert Sede.objects.count() == 1
    assert Area.objects.count() == 1


def test_offcanvas_html(api_admin, empresa):
    for url in (
        URL_EMPRESAS + "gestor-offcanvas/",
        URL_SEDES + "render-offcanvas/",
        URL_AREAS + "render-offcanvas/",
    ):
        resp = api_admin.get(url)
        assert resp.status_code == 200, url
        assert resp["Content-Type"].startswith("text/html")
        assert b"offcanvas" in resp.content
