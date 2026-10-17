import uuid

import pytest
from django.contrib.auth import get_user_model
from rest_framework import status

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor

User = get_user_model()


@pytest.mark.django_db
class TestProveedorIntegration:
    """
    Test suite for verifying the integration of the Proveedor model into the Gastos module.
    Focuses on security (DSV) and data integrity.
    """

    def setup_method(self):
        self.username = "testuser"
        self.password = "password123"

    def _setup_data(self, username, email):
        """Helper: usuario ADMIN, resolucion vigente y proveedor."""
        user = User.objects.create_user(
            username=username, email=email, password=self.password, rol="ADMIN"
        )
        Perfil.objects.get_or_create(user=user)

        resolucion = ResolucionDIAN.objects.create(
            numero_resolucion=f"RES_{username}",
            prefijo="G",
            rango_desde=1,
            rango_hasta=1000,
            fecha_resolucion="2026-01-01",
            fecha_inicio="2026-01-01",
            fecha_fin="2027-01-01",
            vigente=True,
        )

        proveedor = Proveedor.objects.create(
            razon_social=f"Proveedor {username}",
            numero_documento=f"999{username}",
            tipo_documento="NIT",
            activo=True,
        )
        return user, resolucion, proveedor

    def test_create_gasto_with_valid_proveedor(self, client, empresa):
        """Verifica que se pueda crear un gasto con un proveedor existente."""
        user, res, prov = self._setup_data("user1", "u1@t1.com")

        client.force_login(user)
        payload = {
            "descripcion": "Gasto Valido",
            "documento_soporte": {
                "resolucion": res.id,
                "fecha": "2026-05-07",
                "proveedor": prov.id,
                "numero_documento_proveedor": "FACT-123",
                "subtotal": 100000.0,
                "retefuente_porcentaje": 4.0,
                "reteica_porcentaje": 0.0,
            },
        }

        resp = client.post(
            "/api/v1/gastos/",
            data=payload,
            content_type="application/json",
        )

        assert resp.status_code == status.HTTP_201_CREATED
        gasto_id = resp.json()["id"]

        # Verificar en base de datos
        ds = DocumentoSoporte.objects.get(id=gasto_id)
        assert ds.proveedor == prov
        assert ds.vendedor_nombre == prov.razon_social  # Property works

    def test_create_gasto_with_invalid_proveedor_dsv(self, client, empresa):
        """Verifica que el DSV bloquee la creacion de un gasto con un proveedor inexistente."""
        user1, res1, _prov1 = self._setup_data("user1", "u1@t1.com")

        client.force_login(user1)
        payload = {
            "descripcion": "Intento de Ataque IDOR",
            "documento_soporte": {
                "resolucion": res1.id,
                "fecha": "2026-05-07",
                "proveedor": str(uuid.uuid4()),  # proveedor inexistente
                "numero_documento_proveedor": "FACT-666",
                "subtotal": 50000.0,
            },
        }

        resp = client.post(
            "/api/v1/gastos/",
            data=payload,
            content_type="application/json",
        )

        # Debe fallar por Double Semantic Verification (DSV)
        # El business service responde 404 si el proveedor no existe
        assert resp.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND)
        assert (
            "proveedor" in str(resp.json())
            or "detail" in str(resp.json())
            or "error" in str(resp.json())
        )

    def test_list_gastos_shows_proveedor_data(self, client, empresa):
        """Verifica que el listado de gastos incluya la razon social del proveedor."""
        user, res, prov = self._setup_data("user1", "u1@t1.com")

        DocumentoSoporte.objects.create(
            resolucion_dian=res,
            consecutivo=1,
            fecha="2026-05-01",
            proveedor=prov,
            subtotal=1000,
            total=1000,
            descripcion="Gasto con Proveedor",
        )

        client.force_login(user)
        resp = client.get("/api/v1/gastos/")

        assert resp.status_code == status.HTTP_200_OK
        data = resp.json()["results"][0]
        # El serializador GastoListSerializer debe tener ds_vendedor (aplanado)
        assert data["ds_vendedor"] == prov.razon_social
