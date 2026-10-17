"""
Pruebas de humo para API y servicios de clientes (DRF).

Verifica que:
- El servicio de negocio actual crea y actualiza de forma idempotente
- El endpoint principal de clientes responde a un usuario autenticado
"""

import pytest

from apps.clientes.models import Cliente
from apps.clientes.services.services import crear_cliente


@pytest.mark.django_db
def test_service_crear_cliente_idempotente(empresa):
    """Verifica que crear_cliente mantiene idempotencia por documento."""

    data = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": "901000999",
        "razon_social": "CLIENTE S.A.S.",
        "nombre_comercial": "CLIENTE CO",
        "regimen_tributario": "ORDINARIO",
        "email": "ventas@cliente.com",
        "telefono": "3000000000",
        "activo": True,
    }

    c1, creado1 = crear_cliente(data)
    assert creado1 is True
    assert c1.id and c1.razon_social == "CLIENTE S.A.S."

    data2 = {**data, "razon_social": "CLIENTE COLOMBIA S.A.S."}
    c2, creado2 = crear_cliente(data2)
    assert creado2 is False
    assert c2.id == c1.id and c2.razon_social == "CLIENTE COLOMBIA S.A.S."


@pytest.mark.django_db
def test_api_list_clientes_smoke(client, django_user_model, empresa):
    """Smoke test: lista de clientes."""
    user = django_user_model.objects.create(
        username="testuser", email="test@example.com", rol="ADMIN"
    )
    client.force_login(user)

    resp = client.get("/api/v1/clientes/")
    assert resp.status_code == 200, resp.content


@pytest.mark.django_db
def test_model_cliente_basico(empresa):
    """Smoke test del modelo Cliente con campos vigentes."""

    c = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900222333",
        razon_social="Cliente X",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    assert c.id is not None
