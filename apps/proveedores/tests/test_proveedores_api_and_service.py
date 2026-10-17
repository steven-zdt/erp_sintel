"""
Pruebas de humo para API y servicios de proveedores (DRF).

WARNING: v2.40: Actualizado para usar services.py directamente (proveedor_service.py eliminado).
Verifica que los endpoints y servicios respondan correctamente.
"""

import pytest

from apps.proveedores.models import Proveedor
from apps.proveedores.services import (
    actualizar_proveedor,
    crear_proveedor,
    qs_list,
)


@pytest.mark.django_db
def test_crear_proveedor(empresa):
    """Verifica que el servicio crea proveedores correctamente."""

    data = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": "900123456",
        "razon_social": "ACME S.A.S.",
        "nombre_comercial": "ACME",
        "regimen_tributario": "ORDINARIO",
        "responsable_iva": True,
        "email_contacto": "compras@acme.com",
        "telefono_contacto": "3000000000",
        "activo": True,
    }
    p1 = crear_proveedor(data)
    assert p1.id and p1.razon_social == "ACME S.A.S."

    # Actualizar
    data2 = {**data, "razon_social": "ACME COLOMBIA S.A.S."}
    p2 = actualizar_proveedor(p1, data2)
    assert p2.id == p1.id and p2.razon_social == "ACME COLOMBIA S.A.S."


@pytest.mark.django_db
def test_api_list_proveedores_smoke(client, django_user_model, empresa):
    """Smoke test: lista de proveedores."""

    user = django_user_model.objects.create(
        username="testuser", email="test@example.com", rol="ADMIN"
    )
    client.force_login(user)

    resp = client.get("/api/v1/proveedores/")
    assert resp.status_code == 200, resp.content


@pytest.mark.django_db
def test_qs_list_retorna_proveedores(empresa):
    """Verifica que qs_list retorna los proveedores registrados."""

    # Crear proveedor de prueba
    Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="800222333",
        razon_social="Proveedor X",
        regimen_tributario="ORDINARIO",
        activo=True,
    )

    # Verificar que qs_list retorna el proveedor
    qs = qs_list(None)
    assert qs.count() >= 1
    assert qs.filter(razon_social="Proveedor X").exists()
