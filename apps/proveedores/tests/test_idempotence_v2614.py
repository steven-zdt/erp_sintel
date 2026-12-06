"""
Tests de integracion para idempotencia de Proveedores v2.61.4.

Valida:
- Idempotencia: POST 2x = 1 proveedor (update_or_create pattern)
- HTTP status: 201 Created vs 200 OK
"""

import json

import pytest
from django.test import Client
from rest_framework_simplejwt.tokens import AccessToken

from apps.proveedores.models import Proveedor
from apps.proveedores.services.services import crear_proveedor

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def jwt_client(usuario_admin):
    """Cliente HTTP con autenticacion JWT Bearer (usuario rol ADMIN)."""
    client = Client()
    client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {AccessToken.for_user(usuario_admin)}"
    return client


# ---------------------------------------------------------------------------
# Suite 1: Idempotencia a nivel de servicio (sin HTTP)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestIdempotenciaProveedores:
    """Suite: Idempotencia en creacion de proveedores."""

    def test_crear_proveedor_idempotente_post_2x_equals_1(self, empresa):
        """
        v2.61.4: POST 2x con mismos datos = 1 proveedor (IDEMPOTENCIA)

        Valida que update_or_create() previene duplicados:
        - First POST: Create (201)
        - Second POST: Update (200)
        - Result: 1 proveedor, no duplicados
        """
        payload = {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "numero_documento": "901000999",
            "razon_social": "PROVEEDOR ORIGINAL",
            "nombre_comercial": "PROV CO",
            "regimen_tributario": "ORDINARIO",
            "email_contacto": "prov@example.com",
            "telefono_contacto": "3000000000",
            "activo": True,
        }

        proveedor1, creado1 = crear_proveedor(payload)
        assert creado1 is True, "First call should create"
        assert proveedor1.razon_social == "PROVEEDOR ORIGINAL"
        count_after_first = Proveedor.objects.all().count()
        assert count_after_first == 1, "Should have 1 proveedor after first POST"

        proveedor2, creado2 = crear_proveedor(payload)
        assert creado2 is False, "Second call should update (not create)"
        assert proveedor2.id == proveedor1.id, "Should be same proveedor object"
        count_after_second = Proveedor.objects.all().count()
        assert count_after_second == 1, "Should still have 1 proveedor after second POST"

    def test_crear_proveedor_idempotente_actualiza_campos(self, empresa):
        """
        v2.61.4: Campos se actualizan si cambian (update_or_create).

        Valida que update_or_create() actualiza datos adicionales.
        """
        payload_v1 = {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "numero_documento": "901000999",
            "razon_social": "PROVEEDOR V1",
            "nombre_comercial": "PROV CO V1",
            "regimen_tributario": "ORDINARIO",
            "email_contacto": "prov@example.com",
            "telefono_contacto": "3000000000",
            "activo": True,
        }

        proveedor1, creado1 = crear_proveedor(payload_v1)
        assert proveedor1.nombre_comercial == "PROV CO V1"

        payload_v2 = {**payload_v1, "nombre_comercial": "PROV CO V2"}
        proveedor2, creado2 = crear_proveedor(payload_v2)

        assert proveedor2.id == proveedor1.id
        assert creado2 is False
        assert proveedor2.nombre_comercial == "PROV CO V2", "Should update field"
        assert Proveedor.objects.all().count() == 1

    def test_create_proveedor_different_documento_creates_new(self, empresa):
        """
        v2.61.4: Diferentes numeros de documento = registros diferentes.

        Valida que update_or_create() usa lookup fields correctamente.
        """
        payload1 = {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "numero_documento": "901000111",
            "razon_social": "PROVEEDOR 1",
            "nombre_comercial": "PROV 1",
            "regimen_tributario": "ORDINARIO",
            "email_contacto": "prov1@example.com",
            "telefono_contacto": "3000000000",
            "activo": True,
        }

        payload2 = {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "numero_documento": "901000222",
            "razon_social": "PROVEEDOR 2",
            "nombre_comercial": "PROV 2",
            "regimen_tributario": "ORDINARIO",
            "email_contacto": "prov2@example.com",
            "telefono_contacto": "3000000000",
            "activo": True,
        }

        prov1, creado1 = crear_proveedor(payload1)
        assert creado1 is True

        prov2, creado2 = crear_proveedor(payload2)
        assert creado2 is True
        assert prov2.id != prov1.id, "Different documento numbers should create different records"
        assert Proveedor.objects.all().count() == 2


# ---------------------------------------------------------------------------
# Suite 2: HTTP status codes reflejen idempotencia (201 vs 200)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestHTTPStatusCodesProveedores:
    """Suite: HTTP status codes reflejen idempotencia (201 vs 200)."""

    def test_api_create_proveedor_http_201_first_post(self, empresa, jwt_client):
        """
        v2.61.4: First POST = HTTP 201 Created
        """
        payload = {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "numero_documento": "901000301",
            "razon_social": "PROVEEDOR HTTP TEST 201",
            "tipos_suministro": ["MATERIALES"],
            "nombre_comercial": "PROV 201",
            "regimen_tributario": "ORDINARIO",
            "email_contacto": "http201@example.com",
            "telefono_contacto": "3001001001",
            "activo": True,
            # RELEASE-CLOSE/PROVEEDORES-02: JURIDICA exige Representante
            # Legal (Regla Critica 3) -- ver ProveedorBusinessService.
            # crear_proveedor(). Sin esto, la API real rechaza con 400.
            "representante": {
                "tipo_documento": "CC",
                "numero_documento": "1001001001",
                "nombre_completo": "Representante HTTP 201",
            },
        }

        response = jwt_client.post(
            "/api/v1/proveedores/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        response_body = getattr(response, "data", None) or getattr(response, "content", b"")
        assert response.status_code == 201, (
            f"Expected 201, got {response.status_code}: {response_body}"
        )
        data = response.json()
        assert data.get("id") is not None, "Should return created proveedor ID"

    def test_api_create_proveedor_http_400_second_post_duplicado(self, empresa, jwt_client):
        """
        El endpoint POST /api/v1/proveedores/ crea (201) pero no actualiza:
        un segundo POST con el mismo numero_documento debe ser rechazado con
        400 por la validacion "Defensa-en-profundidad (FASE 3)" de
        ProveedorBusinessService.crear_proveedor (ver business_service.py),
        que bloquea documentos duplicados en vez de hacer upsert silencioso.
        Este test reemplaza la expectativa original de v2.61.4 (200/upsert),
        que quedo obsoleta cuando se endurecio esa validacion.
        """
        payload = {
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "numero_documento": "901000302",
            "razon_social": "PROVEEDOR HTTP TEST 200",
            "tipos_suministro": ["MATERIALES"],
            "nombre_comercial": "PROV 200",
            "regimen_tributario": "ORDINARIO",
            "email_contacto": "http200@example.com",
            "telefono_contacto": "3002002002",
            "activo": True,
            "representante": {
                "tipo_documento": "CC",
                "numero_documento": "1002002002",
                "nombre_completo": "Representante HTTP 200",
            },
        }

        # Primer POST: Create
        response1 = jwt_client.post(
            "/api/v1/proveedores/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        assert response1.status_code == 201, (
            f"First POST should return 201, got {response1.status_code}: {response1.content}"
        )

        # Segundo POST con el mismo numero_documento: debe rechazarse (400),
        # no actualizar en silencio.
        response2 = jwt_client.post(
            "/api/v1/proveedores/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        response2_body = getattr(response2, "data", None) or getattr(response2, "content", b"")
        assert response2.status_code == 400, (
            f"Expected 400 (documento duplicado), got {response2.status_code}: {response2_body}"
        )
        assert "numero_documento" in response2.json()
