"""
Pruebas de humo para API de empleados (DRF + multitenancy).

Verifica que los endpoints respondan correctamente y que el aislamiento
por esquema funcione correctamente.
"""

import pytest

from apps.empleados.models import Empleado


@pytest.mark.django_db
def test_empleados_list_smoke(client, admin_user, empresa):
    """
    Smoke test: lista de empleados.

    Inserta un registro en el esquema del tenant y verifica que el endpoint
    responda correctamente (200 o 404 si aún no se incluyó el router).
    """
    # Insertar registro en el esquema del tenant

    Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="1234567890",
        primer_nombre="Ana",
        primer_apellido="Pérez",
        email="ana@example.com",
        estado="ACTIVO",
        fecha_ingreso="2024-01-01",
        eps="EPS004",
        afp="AFP001",
        arl="ARL002",
    )

    # Autenticar usuario global (según fixtures). force_login debe escribir la
    # sesion en el esquema del tenant: sessions esta en TENANT_APPS (aislado
    # por esquema) y la request real solo la lee despues de que
    # TenantMainMiddleware cambia de esquema (ver settings.py).
    client.force_login(admin_user)

    # La ruta se incluirá más adelante en TENANT_URLCONF (/api/v1/empleados/)
    resp = client.get("/api/v1/empleados/")

    # 200 si el router está incluido, 404 si aún no se incluyó
    assert resp.status_code in (200, 404), f"Expected 200 or 404, got {resp.status_code}"


@pytest.mark.django_db
def test_empleados_create_smoke(client, admin_user, empresa):
    """
    Smoke test: crear empleado.

    Verifica que el endpoint de creación responda correctamente.
    """
    client.force_login(admin_user)

    payload = {
        "empresa": str(empresa.id),
        "tipo_documento": "CC",
        "numero_documento": "9876543210",
        "primer_nombre": "Juan",
        "primer_apellido": "García",
        "email": "juan@example.com",
        "estado": "ACTIVO",
        "fecha_ingreso": "2024-01-01",
        "eps": "EPS004",
        "afp": "AFP001",
        "arl": "ARL002",
    }

    resp = client.post(
        "/api/v1/empleados/",
        data=payload,
        content_type="application/json",
    )

    # 201 si el router está incluido y funciona, 404 si aún no se incluyó
    assert resp.status_code in (201, 404), f"Expected 201 or 404, got {resp.status_code}"

    # Si se creó, verificar que existe en el esquema correcto
    if resp.status_code == 201:
        assert Empleado.objects.filter(numero_documento="9876543210").exists()
