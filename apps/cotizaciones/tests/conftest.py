"""
Fixtures de tests de Cotizaciones (single-tenant).

`empresa`, `usuario_*` y `api_*` vienen del conftest raiz. `factory_empresa`
y `factory_cliente` conservan la firma del CRM para no reescribir cada test:
ya no crean esquemas, memberships ni TenantProfile.
"""

import pytest
from django.contrib.auth import get_user_model

from apps.clientes.models import Cliente


@pytest.fixture
def factory_empresa(empresa):
    """Devuelve la Empresa singleton y asegura un superusuario de pruebas."""

    def _create_empresa():
        User = get_user_model()
        if not User.objects.filter(email="admin@test.local").exists():
            User.objects.create_superuser(
                username="admin_test", email="admin@test.local", password="admin123"
            )
        return empresa

    return _create_empresa


@pytest.fixture
def factory_cliente(db):
    def _create_cliente(empresa=None):
        cliente = Cliente.objects.first()
        if not cliente:
            cliente = Cliente.objects.create(
                tipo_persona="JURIDICA",
                tipo_documento="NIT",
                numero_documento="800123456",
                razon_social="CLIENTE TEST S.A.S.",
                direccion="Calle de prueba",
                telefono="3111111111",
                email="cliente@test.com",
                regimen_tributario="ORDINARIO",
            )
        return cliente

    return _create_cliente
