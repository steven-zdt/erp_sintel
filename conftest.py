"""
Fixtures globales (reemplazan TenantTestCase / schema_context de crm_sintel).
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient


@pytest.fixture(autouse=True)
def _media_root_temporal(settings, tmp_path, monkeypatch):
    """Los uploads de los tests (extractos, facturas, anexos) van a un
    directorio temporal, nunca al media/ ni al media_private/ real del proyecto.

    Los storages privados fijan su ruta al importarse (no siguen el setting):
    se les cambia la ubicacion directamente."""
    from apps.compras.requisiciones.models import requisiciones_storage
    from apps.core.models import rut_storage
    from apps.proyectos.models import documentos_storage

    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "media_private"
    for storage in (documentos_storage, requisiciones_storage, rut_storage):
        privado = str(settings.PRIVATE_MEDIA_ROOT)
        monkeypatch.setattr(storage, "base_location", privado, raising=False)
        monkeypatch.setattr(storage, "location", privado, raising=False)


@pytest.fixture
def empresa(db):
    from apps.empresa.models import Empresa

    return Empresa.objects.create(
        razon_social="Sintel Pruebas SAS",
        nit="900123456",
        dv="7",
        direccion="Calle 1 # 2-3",
        owner_email="owner@sintel.co",
    )


def _crear_usuario(email, rol, **extra):
    return get_user_model().objects.create_user(
        email=email, password="x-Clave-123", rol=rol, **extra
    )


@pytest.fixture
def usuario_admin(db):
    return _crear_usuario("admin@sintel.co", "ADMIN", first_name="Ana")


@pytest.fixture
def usuario_operador(db):
    return _crear_usuario("operador@sintel.co", "OPERADOR", first_name="Oscar")


@pytest.fixture
def usuario_visor(db):
    return _crear_usuario("visor@sintel.co", "VISOR", first_name="Vera")


def _api_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def api_admin(usuario_admin):
    return _api_client(usuario_admin)


@pytest.fixture
def api_operador(usuario_operador):
    return _api_client(usuario_operador)


@pytest.fixture
def api_visor(usuario_visor):
    return _api_client(usuario_visor)
