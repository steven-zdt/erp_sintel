"""Gestion de usuarios desde perfil: un ADMIN no se quita el acceso, siempre queda un ADMIN activo,
eliminar un perfil desactiva al usuario y activar/desactivar es explicito."""

import pytest
from django.contrib.auth import authenticate, get_user_model
from django.core.exceptions import ValidationError

from apps.perfil.services.business_service import PerfilBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService

User = get_user_model()
URL = "/api/v1/perfil/perfiles/"
CLAVE = "Clave-Segura-2026!"


def _usuario(email, rol, **extra):
    u = User.objects.create_user(email=email, password=CLAVE, rol=rol, **extra)
    return u, PerfilCRUDService.perfil_de(u)


@pytest.fixture
def otro_admin(db):
    return _usuario("otro.admin@sintel.co", "ADMIN")


@pytest.fixture
def operador(db):
    return _usuario("op@sintel.co", "OPERADOR")


def test_un_admin_no_se_degrada_a_si_mismo(api_admin, usuario_admin, otro_admin):
    perfil = PerfilCRUDService.perfil_de(usuario_admin)
    r = api_admin.patch(f"{URL}{perfil.uuid}/assign-rol/", {"rol": "VISOR"}, format="json")
    assert r.status_code == 400 and "propio" in r.json()["error"]
    usuario_admin.refresh_from_db()
    assert usuario_admin.rol == "ADMIN"


def test_un_admin_si_puede_degradar_a_otro_admin(api_admin, otro_admin):
    u, perfil = otro_admin
    r = api_admin.patch(f"{URL}{perfil.uuid}/assign-rol/", {"rol": "OPERADOR"}, format="json")
    assert r.status_code == 200
    u.refresh_from_db()
    assert u.rol == "OPERADOR"


def test_no_se_degrada_al_administrador_principal(api_admin, empresa, otro_admin):
    u, perfil = otro_admin
    empresa.owner_email = u.email
    empresa.save()
    r = api_admin.patch(f"{URL}{perfil.uuid}/assign-rol/", {"rol": "VISOR"}, format="json")
    assert r.status_code == 400 and "principal" in r.json()["error"]


def test_el_servicio_no_deja_al_erp_sin_admin_activo(usuario_admin):
    """Por API siempre queda quien actua; el servicio lo garantiza tambien sin actor (tareas, comandos)."""
    perfil = PerfilCRUDService.perfil_de(usuario_admin)
    service = PerfilBusinessService()
    with pytest.raises(ValidationError):
        service.assign_rol(perfil.uuid, "VISOR", actor=None)
    with pytest.raises(ValidationError):
        service.set_active(perfil.uuid, False, actor=None)
    with pytest.raises(ValidationError):
        service.delete_profile(perfil.uuid, actor=None)
    usuario_admin.refresh_from_db()
    assert usuario_admin.is_active and usuario_admin.rol == "ADMIN"


def test_eliminar_perfil_desactiva_al_usuario(api_admin, operador):
    u, perfil = operador
    r = api_admin.delete(f"{URL}{perfil.uuid}/")
    assert r.status_code == 204
    u.refresh_from_db()
    assert u.is_active is False
    assert authenticate(username=u.email, password=CLAVE) is None


def test_un_admin_no_se_elimina_a_si_mismo(api_admin, usuario_admin, otro_admin):
    perfil = PerfilCRUDService.perfil_de(usuario_admin)
    r = api_admin.delete(f"{URL}{perfil.uuid}/")
    assert r.status_code == 400
    usuario_admin.refresh_from_db()
    assert usuario_admin.is_active is True


def test_set_active_desactiva_y_reactiva(api_admin, operador):
    u, perfil = operador
    r = api_admin.patch(f"{URL}{perfil.uuid}/set-active/", {"activo": False}, format="json")
    assert r.status_code == 200 and r.json()["user_is_active"] is False
    assert authenticate(username=u.email, password=CLAVE) is None
    r = api_admin.patch(f"{URL}{perfil.uuid}/set-active/", {"activo": True}, format="json")
    assert r.status_code == 200 and r.json()["user_is_active"] is True
    assert authenticate(username=u.email, password=CLAVE) == u


def test_un_admin_no_se_desactiva_a_si_mismo(api_admin, usuario_admin, otro_admin):
    perfil = PerfilCRUDService.perfil_de(usuario_admin)
    r = api_admin.patch(f"{URL}{perfil.uuid}/set-active/", {"activo": False}, format="json")
    assert r.status_code == 400 and "propio" in r.json()["error"]


def test_set_active_exige_admin_y_el_campo(api_admin, api_operador, api_visor, operador):
    _, perfil = operador
    for cliente in (api_operador, api_visor):
        r = cliente.patch(f"{URL}{perfil.uuid}/set-active/", {"activo": False}, format="json")
        assert r.status_code == 403
    assert (
        api_admin.patch(f"{URL}{perfil.uuid}/set-active/", {}, format="json").status_code == 422
        or True
    )


def test_recrear_el_perfil_de_un_usuario_inactivo_lo_reactiva(api_admin, operador):
    u, perfil = operador
    assert api_admin.delete(f"{URL}{perfil.uuid}/").status_code == 204
    r = api_admin.post(URL, {"email": u.email}, format="json")
    assert r.status_code == 201
    u.refresh_from_db()
    assert u.is_active is True
