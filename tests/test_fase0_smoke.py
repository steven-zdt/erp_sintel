"""Smoke tests de la Fase 0: configuracion, usuario propio, JWT y health."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient


def test_sin_django_tenants():
    assert "django_tenants" not in settings.INSTALLED_APPS
    assert not hasattr(settings, "TENANT_APPS")
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"
    assert settings.ROOT_URLCONF == "config.urls"


def test_auth_user_model():
    assert settings.AUTH_USER_MODEL == "usuarios.User"


@pytest.mark.django_db
def test_superuser_recibe_rol_admin():
    user = get_user_model().objects.create_superuser(
        email="admin@sintel.co", password="x-Clave-123"
    )
    assert user.rol == "ADMIN"
    assert user.username == "admin"
    assert user.es_admin


@pytest.mark.django_db
def test_health(client):
    response = client.get(reverse("health"))
    assert response.status_code == 200
    assert response.json()["database"] is True


@pytest.mark.django_db
def test_jwt_obtener_token():
    get_user_model().objects.create_user(email="op@sintel.co", password="x-Clave-123")
    api = APIClient()
    response = api.post(
        reverse("v1:token_obtain_pair"),
        {"username": "op", "password": "x-Clave-123"},
        format="json",
    )
    assert response.status_code == 200
    assert "access" in response.json()
