"""
Lookup publico solo por uuid en contabilidad (Fase 4).

Heredado del CRM: `get_*_by_identifier` aceptaba tambien el PK entero y los
`except Exception` de los viewsets respondian 500 cuando el registro no existia
(GET de un asiento inexistente = 500). Ahora: uuid inexistente o mal formado
-> 404, PK entero -> 404, y los offcanvas de editar cuenta/periodo envian el
uuid (antes el PATCH iba al PK).
"""

import uuid
from datetime import date

from rest_framework import status

from apps.contabilidad.models import AsientoContable, CuentaContable, PeriodoContable
from tests.base import APITestCase

BASE = "/api/v1/contabilidad"


class LookupUuidContabilidadTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.cuenta = CuentaContable.objects.create(
            codigo="110505", nombre="Caja", tipo="ACTIVO", activa=True
        )
        self.asiento = AsientoContable.objects.create(
            numero="AS-UUID", fecha="2026-01-15", descripcion="Lookup", estado="BORRADOR"
        )
        self.periodo = PeriodoContable.objects.create(
            periodo="2026-01",
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2026, 1, 31),
            estado="ABIERTO",
        )

    def test_inexistente_o_mal_formado_responde_404(self):
        for recurso in ("asientos-contables", "cuentas-contables", "periodos-contables"):
            for valor in (uuid.uuid4(), "no-es-uuid"):
                for sufijo in ("", "render-offcanvas/detalle/", "render-offcanvas/editar/"):
                    url = f"{BASE}/{recurso}/{valor}/{sufijo}"
                    with self.subTest(url=url):
                        self.assertEqual(self.tget(url).status_code, status.HTTP_404_NOT_FOUND)

    def test_pk_entero_no_sirve_de_lookup(self):
        for recurso, obj in (
            ("asientos-contables", self.asiento),
            ("cuentas-contables", self.cuenta),
            ("periodos-contables", self.periodo),
        ):
            with self.subTest(recurso=recurso):
                self.assertEqual(
                    self.tget(f"{BASE}/{recurso}/{obj.id}/").status_code,
                    status.HTTP_404_NOT_FOUND,
                )
                self.assertEqual(
                    self.tget(f"{BASE}/{recurso}/{obj.uuid}/").status_code,
                    status.HTTP_200_OK,
                )

    def test_offcanvas_editar_lleva_el_uuid_y_el_patch_por_uuid_funciona(self):
        for recurso, obj, campo, valor in (
            ("cuentas-contables", self.cuenta, "nombre", "Caja general"),
            ("periodos-contables", self.periodo, "observaciones", "Revisado"),
        ):
            with self.subTest(recurso=recurso):
                html = self.tget(f"{BASE}/{recurso}/{obj.uuid}/render-offcanvas/editar/")
                self.assertEqual(html.status_code, status.HTTP_200_OK)
                self.assertIn(
                    f'id="input-id" name="uuid" value="{obj.uuid}"', html.content.decode()
                )

                resp = self.tpatch(f"{BASE}/{recurso}/{obj.uuid}/", {campo: valor})
                self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
                obj.refresh_from_db()
                self.assertEqual(getattr(obj, campo), valor)
