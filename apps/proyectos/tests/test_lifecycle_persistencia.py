"""
Ciclo de Vida Controlado v4.0 - Persistencia real (Fase 47 de la mision).

Mismo criterio que el ya establecido en test_avanzar_fase_persistencia.py:
nunca confiar en el body 200 de la respuesta como evidencia de que algo
quedo en Postgres -- siempre releer con Proyecto.objects.get() despues.
Aqui se repite el patron para las 4 transiciones reales del ciclo de vida,
con los documentos requeridos ya cargados.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient

from apps.proyectos.models import DocumentoProyecto, HistorialFaseProyecto, Proyecto

from .conftest import dejar_listo_para_cierre

# El gate INICIO -> PLANEACION exige aprobacion de Inicio; se abre con el fixture del conftest.
pytestmark = pytest.mark.usefixtures("gate_inicio_abierto")

User = get_user_model()


def _doc(proyecto, tipo, fase):
    return DocumentoProyecto.objects.create(
        proyecto=proyecto,
        fase=fase,
        tipo_documento=tipo,
        activo=True,
    )


@pytest.mark.django_db
class TestLifecyclePersistencia:
    @pytest.fixture(autouse=True)
    def setup(self, tenant1):
        self.user = User.objects.create_user(
            email="lifecycle-persist@test.com", password="test123", rol="ADMIN"
        )

    def _avanzar(self, client, proyecto_uuid, fase):
        return client.post(
            f"/api/v1/proyectos/{proyecto_uuid}/avanzar-fase/",
            {"fase": fase},
            format="json",
        )

    def test_ciclo_completo_persiste_cada_transicion_en_bd(self, tenant1):
        proyecto = Proyecto.objects.create(
            nombre="Proyecto Ciclo Completo",
            fase_actual="BORRADOR",
        )
        proyecto_uuid = proyecto.uuid

        client = APIClient()
        client.force_authenticate(user=self.user)

        # BORRADOR -> INICIO (sin gate documental)
        r1 = self._avanzar(client, proyecto_uuid, "INICIO")
        assert r1.status_code == status.HTTP_200_OK, r1.data
        assert Proyecto.objects.get(pk=proyecto.pk).fase_actual == "INICIO"

        # INICIO -> PLANEACION (requiere expediente de inicio)
        _doc(proyecto, "ORDEN_COMPRA", "INICIO")
        _doc(proyecto, "AUTORIZACION", "INICIO")
        _doc(proyecto, "COTIZACION_APROBADA", "INICIO")
        r2 = self._avanzar(client, proyecto_uuid, "PLANEACION")
        assert r2.status_code == status.HTTP_200_OK, r2.data
        assert Proyecto.objects.get(pk=proyecto.pk).fase_actual == "PLANEACION"

        # PLANEACION -> EJECUCION (requiere acta + cronograma)
        _doc(proyecto, "ACTA_INICIO", "PLANEACION")
        _doc(proyecto, "CRONOGRAMA", "PLANEACION")
        r3 = self._avanzar(client, proyecto_uuid, "EJECUCION")
        assert r3.status_code == status.HTTP_200_OK, r3.data
        assert Proyecto.objects.get(pk=proyecto.pk).fase_actual == "EJECUCION"

        # EJECUCION -> CIERRE (requiere acta de entrega + informe final)
        _doc(proyecto, "ACTA_ENTREGA", "EJECUCION")
        _doc(proyecto, "INFORME_FINAL", "EJECUCION")
        dejar_listo_para_cierre(proyecto)
        r4 = self._avanzar(client, proyecto_uuid, "CIERRE")
        assert r4.status_code == status.HTTP_200_OK, r4.data
        assert Proyecto.objects.get(pk=proyecto.pk).fase_actual == "CIERRE"

        # El historial debe reflejar las 4 transiciones reales, en orden,
        # cada una releida de BD (no del objeto en memoria de la vista).
        historial = list(
            HistorialFaseProyecto.objects.filter(proyecto=proyecto).order_by("created_at")
        )
        assert [h.fase_nueva for h in historial] == [
            "INICIO",
            "PLANEACION",
            "EJECUCION",
            "CIERRE",
        ]
        assert [h.fase_anterior for h in historial] == [
            "BORRADOR",
            "INICIO",
            "PLANEACION",
            "EJECUCION",
        ]

    def test_avanza_sin_documentos_y_persiste(self, tenant1):
        """
        2026-09-18: el checklist documental dejo de ser un gate bloqueante.
        Un proyecto sin ningun documento cargado DEBE poder avanzar de fase y
        persistir el cambio + su historial (antes devolvia 400
        "missing_documents" y dejaba el proyecto atascado).
        """
        proyecto = Proyecto.objects.create(
            nombre="Proyecto Sin Documentos",
            fase_actual="INICIO",
        )
        proyecto_uuid = proyecto.uuid

        client = APIClient()
        client.force_authenticate(user=self.user)

        response = self._avanzar(client, proyecto_uuid, "PLANEACION")

        assert response.status_code == status.HTTP_200_OK, response.data

        proyecto_en_bd = Proyecto.objects.get(pk=proyecto.pk)
        assert proyecto_en_bd.fase_actual == "PLANEACION"
        assert HistorialFaseProyecto.objects.filter(proyecto=proyecto).count() == 1

    def test_transicion_no_adyacente_no_persiste_nada(self, tenant1):
        """
        La maquina de estados SI sigue siendo estricta: un salto de fase
        (INICIO -> CIERRE) se rechaza con 400 y no deja efectos parciales.
        Es la unica clase de bloqueo que queda tras volver opcionales los
        documentos.
        """
        proyecto = Proyecto.objects.create(
            nombre="Proyecto Salto Invalido",
            fase_actual="INICIO",
        )
        proyecto_uuid = proyecto.uuid

        client = APIClient()
        client.force_authenticate(user=self.user)

        response = self._avanzar(client, proyecto_uuid, "CIERRE")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

        proyecto_en_bd = Proyecto.objects.get(pk=proyecto.pk)
        assert proyecto_en_bd.fase_actual == "INICIO"
        assert HistorialFaseProyecto.objects.filter(proyecto=proyecto).count() == 0


class TestHistorialFaseViaPatch:
    """PATCH con `fase_actual` y `avanzar-fase` dejan el mismo rastro: quien hizo el cambio."""

    @pytest.fixture(autouse=True)
    def setup(self, tenant1):
        self.user = User.objects.create_user(
            email="lifecycle-patch@test.com", password="test123", rol="ADMIN"
        )

    def test_patch_de_fase_registra_el_usuario_en_el_historial(self, tenant1):
        proyecto = Proyecto.objects.create(nombre="Proyecto Patch Fase", fase_actual="BORRADOR")
        client = APIClient()
        client.force_authenticate(user=self.user)

        response = client.patch(
            f"/api/v1/proyectos/{proyecto.uuid}/",
            {"fase_actual": "INICIO"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK, response.data
        historial = HistorialFaseProyecto.objects.get(proyecto=proyecto)
        assert historial.fase_nueva == "INICIO"
        assert historial.usuario is not None
        assert historial.usuario.user_id == self.user.id
