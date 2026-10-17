"""
Fixtures de tests de Empleados (single-tenant).

`empresa`, `usuario_*` y `api_*` vienen del conftest raiz.
"""

import pytest


@pytest.fixture
def admin_user(db, empresa):
    """Superusuario (rol efectivo ADMIN) con Perfil, como el admin del CRM."""
    from django.contrib.auth import get_user_model

    from apps.perfil.models import Perfil

    user = get_user_model().objects.create_superuser(
        username="admin_test", email="admin@test.local", password="admin123"
    )
    Perfil.objects.get_or_create(user=user)
    return user
