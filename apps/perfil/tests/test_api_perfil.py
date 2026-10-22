"""API de Perfil y Departamento (rol en User, sin tenant)."""

import pytest
from django.contrib.auth import get_user_model

from apps.perfil.models import Departamento, Perfil

pytestmark = pytest.mark.django_db

URL = "/api/v1/perfil/perfiles/"
URL_DEPTOS = "/api/v1/perfil/departamentos/"


def test_me_crea_perfil_y_expone_rol(api_operador, usuario_operador):
    resp = api_operador.get(URL + "me/")
    assert resp.status_code == 200, resp.json()
    data = resp.json()
    assert data["rol"] == "OPERADOR"
    assert data["user_email"] == usuario_operador.email
    assert "edit" in data["available_actions"]
    assert Perfil.objects.filter(user=usuario_operador).exists()


def test_me_auto_admin_por_owner_email(empresa):
    from rest_framework.test import APIClient

    owner = get_user_model().objects.create_user(email="owner@sintel.co", password="x")
    client = APIClient()
    client.force_authenticate(owner)
    assert client.get(URL + "me/").json()["rol"] == "ADMIN"


def test_me_patch(api_visor):
    resp = api_visor.patch(URL + "me/", {"cargo": "Analista"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["cargo"] == "Analista"


def test_admin_crea_colaborador_nuevo(api_admin):
    depto = Departamento.objects.create(nombre="Finanzas")
    resp = api_admin.post(
        URL,
        {
            "email": "Nuevo@Sintel.co",
            "first_name": "Nora",
            "cargo": "Contadora",
            "departamento_uuid": str(depto.uuid),
            "rol": "OPERADOR",
        },
        format="json",
    )
    assert resp.status_code == 201, resp.json()
    data = resp.json()
    assert data["user_email"] == "nuevo@sintel.co"
    assert data["rol"] == "OPERADOR"
    assert data["departamento_nombre"] == "Finanzas"
    user = get_user_model().objects.get(email="nuevo@sintel.co")
    assert not user.has_usable_password()

    dup = api_admin.post(URL, {"email": "nuevo@sintel.co"}, format="json")
    assert dup.status_code == 400


def test_no_admin_no_crea_ni_asigna_rol(api_operador, usuario_visor):
    perfil = Perfil.objects.create(user=usuario_visor)
    assert api_operador.post(URL, {"email": "x@y.co", "first_name": "X"}).status_code == 403
    resp = api_operador.patch(f"{URL}{perfil.uuid}/assign-rol/", {"rol": "ADMIN"}, format="json")
    assert resp.status_code == 403


def test_assign_rol_actualiza_user(api_admin, usuario_visor):
    perfil = Perfil.objects.create(user=usuario_visor)
    resp = api_admin.patch(f"{URL}{perfil.uuid}/assign-rol/", {"rol": "OPERADOR"}, format="json")
    assert resp.status_code == 200, resp.json()
    usuario_visor.refresh_from_db()
    assert usuario_visor.rol == "OPERADOR"

    invalido = api_admin.patch(f"{URL}{perfil.uuid}/assign-rol/", {"rol": "ROOT"}, format="json")
    assert invalido.status_code == 400


def test_listado_detalle_y_edicion(api_admin, usuario_visor):
    perfil = Perfil.objects.create(user=usuario_visor, cargo="Aux")
    listado = api_admin.get(URL).json()
    assert listado["count"] == 1
    assert api_admin.get(f"{URL}{perfil.uuid}/").json()["cargo"] == "Aux"
    resp = api_admin.patch(f"{URL}{perfil.uuid}/", {"cargo": "Jefe"}, format="json")
    assert resp.status_code == 200, resp.json()
    assert resp.json()["cargo"] == "Jefe"


def test_eliminar_guards(api_admin, usuario_admin, usuario_visor, empresa):
    propio = Perfil.objects.create(user=usuario_admin)
    assert api_admin.delete(f"{URL}{propio.uuid}/").status_code == 400

    owner = get_user_model().objects.create_user(email="owner@sintel.co", password="x")
    perfil_owner = Perfil.objects.create(user=owner)
    assert api_admin.delete(f"{URL}{perfil_owner.uuid}/").status_code == 400

    otro = Perfil.objects.create(user=usuario_visor)
    assert api_admin.delete(f"{URL}{otro.uuid}/").status_code == 204


def test_departamentos_crud(api_admin, api_visor):
    resp = api_admin.post(URL_DEPTOS, {"nombre": "TI"}, format="json")
    assert resp.status_code == 201, resp.json()
    uuid = resp.json()["uuid"]
    assert api_admin.post(URL_DEPTOS, {"nombre": "ti"}, format="json").status_code == 400
    assert api_visor.post(URL_DEPTOS, {"nombre": "RRHH"}, format="json").status_code == 403
    assert api_visor.get(URL_DEPTOS).json()["count"] == 1
    assert api_admin.delete(f"{URL_DEPTOS}{uuid}/").status_code == 204


def test_offcanvas_html(api_admin, usuario_visor):
    perfil = Perfil.objects.create(user=usuario_visor)
    for url in (
        URL + "render-offcanvas/crear/",
        f"{URL}{perfil.uuid}/render-offcanvas/editar/",
        f"{URL}{perfil.uuid}/render-offcanvas/detalle/",
    ):
        resp = api_admin.get(url)
        assert resp.status_code == 200, url
        assert b"offcanvas" in resp.content


def test_tabla_htmx(client, usuario_admin, usuario_visor):
    Perfil.objects.create(user=usuario_visor)
    client.force_login(usuario_admin)
    resp = client.get("/ui/perfil/tabla/")
    assert resp.status_code == 200
    assert b"tabla-perfiles" in resp.content


def test_perfil_de_crea_el_perfil_perezoso(usuario_visor):
    """Autor/solicitante de documentos: un usuario solo-API puede no tener Perfil aun."""
    from django.contrib.auth.models import AnonymousUser

    from apps.perfil.services.crud_service import PerfilCRUDService

    Perfil.objects.filter(user=usuario_visor).delete()
    perfil = PerfilCRUDService.perfil_de(usuario_visor)
    assert perfil is not None and perfil.user_id == usuario_visor.pk
    assert PerfilCRUDService.perfil_de(usuario_visor) == perfil  # idempotente
    assert PerfilCRUDService.perfil_de(AnonymousUser()) is None
    assert PerfilCRUDService.perfil_de(None) is None
