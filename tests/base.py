"""
Clase base para tests estilo unittest (reemplaza SintelTenantTestCase de crm_sintel).

Configura por test:
- self.empresa: singleton Empresa
- self.user: usuario rol ADMIN con Perfil (self.perfil)
- self.api_client: APIClient autenticado
- self.client: Client de Django con sesion iniciada

Uso:
    from tests.base import SintelTestCase

    class MiTest(SintelTestCase):
        def test_algo(self):
            resp = self.api_client.get("/api/v1/empresas/mi-empresa/")
            self.assertEqual(resp.status_code, 200)
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient


class SintelTestCase(TestCase):
    user_email = "admin@test.sintel.local"
    user_password = "testpass123"

    def setUp(self):
        super().setUp()
        from apps.empresa.models import Empresa
        from apps.perfil.models import Perfil

        self.empresa = Empresa.objects.first() or Empresa.objects.create(
            razon_social="Sintel Pruebas SAS",
            nit="900123456",
            dv="7",
            direccion="Calle 1 # 2-3",
            owner_email=self.user_email,
        )
        self.user = get_user_model().objects.create_user(
            email=self.user_email,
            username="admin",
            password=self.user_password,
            rol="ADMIN",
            is_staff=True,
        )
        self.perfil, _ = Perfil.objects.get_or_create(user=self.user)

        self.api_client = APIClient()
        self.api_client.force_authenticate(user=self.user)
        self.client.force_login(self.user)

    def set_empresa(self, **campos):
        """Ajusta la Empresa singleton. Los tests del CRM creaban su propia
        Empresa por esquema con un NIT concreto (que deben coincidir con el de
        sus XML); aqui se actualiza la unica que existe."""
        for campo, valor in campos.items():
            setattr(self.empresa, campo, valor)
        self.empresa.save()
        return self.empresa


class APITestCase(SintelTestCase):
    """
    Reemplaza TenantAPITestCase de crm_sintel: mismos helpers JSON
    (tget/tpost/tput/tpatch/tdelete) sobre el Client con sesion iniciada,
    mas `self.jwt_token` para los tests que envian Bearer explicito.
    """

    def setUp(self):
        super().setUp()
        from rest_framework_simplejwt.tokens import AccessToken

        self.jwt_token = str(AccessToken.for_user(self.user))

    def _json_kwargs(self, data, kwargs):
        import json

        if data is not None:
            kwargs["data"] = json.dumps(data)
            kwargs["content_type"] = "application/json"
        return kwargs

    def tget(self, url, **kwargs):
        return self.client.get(url, **kwargs)

    def tpost(self, url, data=None, **kwargs):
        return self.client.post(url, **self._json_kwargs(data, kwargs))

    def tput(self, url, data=None, **kwargs):
        return self.client.put(url, **self._json_kwargs(data, kwargs))

    def tpatch(self, url, data=None, **kwargs):
        return self.client.patch(url, **self._json_kwargs(data, kwargs))

    def tdelete(self, url, **kwargs):
        return self.client.delete(url, **kwargs)

    def assertJSONResponse(self, response, expected_status=200):
        self.assertEqual(response.status_code, expected_status)
        self.assertIn("application/json", response["content-type"])

    def assertPaginationFormat(self, response_data):
        for key in ("count", "next", "previous", "results"):
            self.assertIn(key, response_data)
        self.assertIsInstance(response_data["results"], list)
