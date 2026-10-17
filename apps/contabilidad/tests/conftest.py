"""
Fixtures de tests de Contabilidad (single-tenant).

`empresa`, `usuario_*` y `api_*` vienen del conftest raiz. Contabilidad se
adelanto a facturas/gastos/compras (PLAN 2.1): los tests que necesitan esas
apps se marcan con `requiere_*` y se activan solos al migrarlas.
"""

import pytest


@pytest.fixture
def admin_user(db, empresa):
    """Superusuario (rol efectivo ADMIN) con Perfil."""
    from django.contrib.auth import get_user_model

    from apps.perfil.models import Perfil

    user = get_user_model().objects.create_superuser(
        username="admin_test", email="admin@test.local", password="admin123"
    )
    Perfil.objects.get_or_create(user=user)
    return user
