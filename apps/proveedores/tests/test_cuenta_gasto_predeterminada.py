"""
Cuenta de gasto predeterminada del Proveedor: validacion por API y persistencia.

La cuenta la consume el extractor de facturas para no dejar toda compra en la cuenta generica de la plantilla
(519595). Si se pudiera guardar un codigo inexistente o una cuenta de grupo, la contabilizacion de la siguiente
compra fallaria, asi que la regla (existe, activa y auxiliar de nivel 6) se valida al guardar.
"""

from io import StringIO

from django.core.management import call_command
from rest_framework.exceptions import ValidationError

from apps.contabilidad.models import CuentaContable
from apps.proveedores.models import Proveedor
from apps.proveedores.services.business_service import validar_cuenta_gasto_predeterminada
from tests.base import APITestCase

URL = "/api/v1/proveedores/"
AUXILIAR = "519530"  # "Utiles, Papeleria y Fotocopias", nivel 6
GRUPO = "5195"  # "Otros gastos de personal", nivel 4


class CuentaGastoPredeterminadaTests(APITestCase):
    def setUp(self):
        super().setUp()
        call_command("seed_cuentas_puc_pymes", stdout=StringIO(), stderr=StringIO())
        self.proveedor = Proveedor.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900800001",
            razon_social="Proveedor con cuenta",
        )

    def _patch(self, valor):
        return self.tpatch(
            f"{URL}{self.proveedor.uuid}/", {"cuenta_gasto_predeterminada": valor}
        )

    def test_una_cuenta_auxiliar_valida_se_guarda(self):
        r = self._patch(AUXILIAR)
        self.assertEqual(r.status_code, 200, r.content)
        self.proveedor.refresh_from_db()
        self.assertEqual(self.proveedor.cuenta_gasto_predeterminada, AUXILIAR)
        self.assertEqual(r.json()["cuenta_gasto_predeterminada"], AUXILIAR)

    def test_vacio_borra_la_cuenta_y_vuelve_a_la_plantilla(self):
        self.proveedor.cuenta_gasto_predeterminada = AUXILIAR
        self.proveedor.save(update_fields=["cuenta_gasto_predeterminada"])
        self.assertEqual(self._patch("").status_code, 200)
        self.proveedor.refresh_from_db()
        self.assertEqual(self.proveedor.cuenta_gasto_predeterminada, "")

    def test_una_cuenta_que_no_existe_se_rechaza(self):
        r = self._patch("999999")
        self.assertIn(r.status_code, (400, 422), r.content)
        self.assertIn("cuenta_gasto_predeterminada", r.json())
        self.proveedor.refresh_from_db()
        self.assertEqual(self.proveedor.cuenta_gasto_predeterminada, "")

    def test_una_cuenta_de_grupo_se_rechaza_por_no_ser_auxiliar(self):
        r = self._patch(GRUPO)
        self.assertIn(r.status_code, (400, 422), r.content)
        self.assertIn("auxiliar", str(r.json()["cuenta_gasto_predeterminada"]))

    def test_una_cuenta_inactiva_se_rechaza(self):
        CuentaContable.objects.filter(codigo=AUXILIAR).update(activa=False)
        r = self._patch(AUXILIAR)
        self.assertIn(r.status_code, (400, 422), r.content)
        self.assertIn("inactiva", str(r.json()["cuenta_gasto_predeterminada"]))

    def test_la_regla_vive_en_el_service_layer(self):
        """El flujo desde el RUT no pasa por el serializer: debe validar con la misma funcion."""
        self.assertEqual(validar_cuenta_gasto_predeterminada(f"  {AUXILIAR} "), AUXILIAR)
        self.assertEqual(validar_cuenta_gasto_predeterminada(None), "")
        with self.assertRaises(ValidationError):
            validar_cuenta_gasto_predeterminada(GRUPO)
