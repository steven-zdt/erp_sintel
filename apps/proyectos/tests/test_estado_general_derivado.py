"""
Estado general de cara al usuario, DERIVADO de la fase (decision del usuario 2026-11-15, D3 del
PLAN_ACCION_CORRECCION_APP_PROYECTOS): se mapea sobre los estados existentes, sin columna nueva.

Mapa: BORRADOR -> "Por iniciar"; INICIO/PLANEACION/EJECUCION -> "En proceso"; CIERRE -> "En proceso" hasta el cierre definitivo (cierre_definitivo_en) y luego "Cerrado".
"""

from rest_framework import status

from apps.proyectos.models import Proyecto
from tests.base import SintelTestCase


class EstadoGeneralDerivadoTests(SintelTestCase):
    def test_propiedad_mapea_cada_fase(self):
        casos = {
            "BORRADOR": ("POR_INICIAR", "Por iniciar"),
            "INICIO": ("EN_PROCESO", "En proceso"),
            "PLANEACION": ("EN_PROCESO", "En proceso"),
            "EJECUCION": ("EN_PROCESO", "En proceso"),
            "CIERRE": ("EN_PROCESO", "En proceso"),  # hasta el cierre definitivo
        }
        proyecto = Proyecto(nombre="P", codigo="EG-1")
        for fase, (codigo, etiqueta) in casos.items():
            proyecto.fase_actual = fase
            assert proyecto.estado_general == codigo, fase
            assert proyecto.estado_general_display == etiqueta, fase
        from django.utils import timezone

        proyecto.cierre_definitivo_en = timezone.now()
        assert proyecto.estado_general == "CERRADO"
        assert proyecto.estado_general_display == "Cerrado"

    def test_api_detalle_expone_estado_general(self):
        proyecto = Proyecto.objects.create(
            nombre="Proyecto estado general", codigo="EG-API-1", fase_actual="BORRADOR"
        )
        resp = self.client.get(f"/api/v1/proyectos/{proyecto.uuid}/")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["estado_general"] == "POR_INICIAR"
        assert resp.data["estado_general_display"] == "Por iniciar"

    def test_api_lista_expone_estado_general(self):
        from django.utils import timezone

        Proyecto.objects.create(
            nombre="Proyecto lista estado",
            codigo="EG-API-2",
            fase_actual="CIERRE",
            cierre_definitivo_en=timezone.now(),
        )
        resp = self.client.get("/api/v1/proyectos/")
        assert resp.status_code == status.HTTP_200_OK
        filas = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        fila = next(f for f in filas if f["codigo"] == "EG-API-2")
        assert fila["estado_general"] == "CERRADO"
        assert fila["estado_general_display"] == "Cerrado"
