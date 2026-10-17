"""
Ciclo de Vida Controlado v4.0 - Descarga segura de documentos (Fase 7/49 mision).

El storage de DocumentoProyecto es privado (PRIVATE_MEDIA_ROOT, fuera de
MEDIA_ROOT/nginx publico) -- la UNICA forma soportada de leer el archivo es
el endpoint autenticado `.../documentos/{uuid}/descargar/`, que debe:
1. Servir el contenido real para el proyecto dueno.
2. Dar 404 (nunca el archivo) si el uuid pertenece a otro proyecto.
"""

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework import status
from rest_framework.test import APIClient

from apps.proyectos.models import Proyecto
from apps.proyectos.services.documentos_service import DocumentosBusinessService

User = get_user_model()


def _pdf(nombre="autorizacion.pdf", contenido=b"%PDF-1.4\ncontenido real de prueba"):
    return SimpleUploadedFile(nombre, contenido, content_type="application/pdf")


def _crear_usuario_admin(email):
    return User.objects.create_user(email=email, password="test123", rol="ADMIN")


@pytest.mark.django_db
class TestDescargaSegura:
    @pytest.fixture(autouse=True)
    def setup(self, tenant1):
        self.user1 = _crear_usuario_admin("descarga-doc-t1@test.com")

    def test_descarga_valida_devuelve_el_archivo_real(self, tenant1):
        proyecto = Proyecto.objects.create(nombre="Proyecto Descarga", fase_actual="INICIO")
        documento = DocumentosBusinessService.crear_documento(
            proyecto,
            tipo_documento="AUTORIZACION",
            archivo=_pdf(contenido=b"%PDF-1.4\ncontenido-unico-12345"),
        )
        proyecto_uuid, documento_uuid = proyecto.uuid, documento.uuid

        client = APIClient()
        client.force_authenticate(user=self.user1)
        response = client.get(
            f"/api/v1/proyectos/{proyecto_uuid}/documentos/{documento_uuid}/descargar/",
        )

        assert response.status_code == status.HTTP_200_OK
        contenido = b"".join(response.streaming_content) if response.streaming else response.content
        assert b"contenido-unico-12345" in contenido

    def test_documento_de_otro_proyecto_da_404(self, tenant1):
        proyecto_a = Proyecto.objects.create(nombre="Proyecto A", fase_actual="INICIO")
        proyecto_b = Proyecto.objects.create(nombre="Proyecto B", fase_actual="INICIO")
        documento_de_a = DocumentosBusinessService.crear_documento(
            proyecto_a,
            tipo_documento="AUTORIZACION",
            archivo=_pdf(),
        )
        proyecto_b_uuid, documento_uuid = proyecto_b.uuid, documento_de_a.uuid

        client = APIClient()
        client.force_authenticate(user=self.user1)
        response = client.get(
            f"/api/v1/proyectos/{proyecto_b_uuid}/documentos/{documento_uuid}/descargar/",
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_subida_via_api_y_descarga_end_to_end(self, tenant1):
        proyecto = Proyecto.objects.create(nombre="Proyecto E2E", fase_actual="INICIO")
        proyecto_uuid = proyecto.uuid

        client = APIClient()
        client.force_authenticate(user=self.user1)

        response_subida = client.post(
            f"/api/v1/proyectos/{proyecto_uuid}/documentos/",
            {"tipo_documento": "AUTORIZACION", "archivo": _pdf(contenido=b"%PDF-1.4\ne2e-content")},
            format="multipart",
        )
        assert response_subida.status_code == status.HTTP_201_CREATED, response_subida.data
        documento_uuid = response_subida.data["uuid"]

        response_lista = client.get(
            f"/api/v1/proyectos/{proyecto_uuid}/documentos/",
        )
        assert response_lista.status_code == status.HTTP_200_OK
        assert len(response_lista.data) == 1
        assert "archivo" not in response_lista.data[0], (
            "El listado no debe exponer la ruta fisica del archivo -- solo metadatos."
        )

        response_descarga = client.get(
            f"/api/v1/proyectos/{proyecto_uuid}/documentos/{documento_uuid}/descargar/",
        )
        assert response_descarga.status_code == status.HTTP_200_OK

    def test_subida_con_archivo_invalido_es_rechazada_400(self, tenant1):
        proyecto = Proyecto.objects.create(nombre="Proyecto Rechazo", fase_actual="INICIO")
        proyecto_uuid = proyecto.uuid

        client = APIClient()
        client.force_authenticate(user=self.user1)
        archivo_falso = SimpleUploadedFile(
            "malware.exe", b"MZ\x90\x00", content_type="application/octet-stream"
        )

        response = client.post(
            f"/api/v1/proyectos/{proyecto_uuid}/documentos/",
            {"tipo_documento": "AUTORIZACION", "archivo": archivo_falso},
            format="multipart",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
