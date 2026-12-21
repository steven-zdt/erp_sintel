"""API del servicio RUT Digest (el OCR se reemplaza por un resultado simulado: pruebas rapidas y sin OCR)."""

import csv
import io
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from services.rut_digest import trabajos
from services.rut_digest.contracts import NoEsRutError, OcrNoDisponibleError
from services.rut_digest.parser_ocr import interpretar
from tests.datos_privados import leer_json

URL = "/api/v1/documentos/rut/digest/"
FIXTURE = Path(__file__).parent / "fixtures" / "rut_sintel_ocr_pasada1.json"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"


@pytest.fixture(autouse=True)
def _digest_simulado(monkeypatch):
    """digest_ruta sin OCR: usa la salida real del OCR guardada (pasada 1) con el parser."""
    paginas = leer_json(FIXTURE)["paginas"]
    monkeypatch.setattr(trabajos, "digest_ruta", lambda ruta: interpretar(paginas, None))


def _pdf(contenido=PDF, nombre="rut.pdf"):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return {"archivo": SimpleUploadedFile(nombre, contenido, content_type="application/pdf")}


def test_requiere_autenticacion_y_rol(client, api_visor):
    assert client.post(URL, _pdf()).status_code in (401, 403)
    assert api_visor.post(URL + "?modo=sync", _pdf(), format="multipart").status_code == 403


def test_modo_sync_devuelve_json(api_operador):
    r = api_operador.post(URL + "?modo=sync", _pdf(), format="multipart")
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["estado"] == "LISTO" and cuerpo["estado_digest"] == "REQUIERE_REVISION"
    assert cuerpo["datos"]["identificacion"]["nit"] == "901123299"
    assert cuerpo["datos"]["identificacion"]["razon_social"] == "SINTEL TECNOLOGY SAS"


def test_formatos_csv_y_xml(api_admin):
    r = api_admin.post(URL + "?modo=sync&formato=csv", _pdf(), format="multipart")
    assert r.status_code == 200 and r["Content-Type"].startswith("text/csv")
    filas = dict(list(csv.reader(io.StringIO(r.content.decode())))[1:])
    assert filas["identificacion.nit"] == "901123299"

    r = api_admin.post(URL + "?modo=sync&formato=xml", _pdf(), format="multipart")
    assert r["Content-Type"].startswith("application/xml")
    assert ET.fromstring(r.content).findtext("identificacion/nit") == "901123299"

    assert (
        api_admin.post(URL + "?modo=sync&formato=pdf", _pdf(), format="multipart").status_code
        == 400
    )


def test_errores_de_entrada(api_admin):
    r = api_admin.post(URL + "?modo=sync", {}, format="multipart")
    assert r.status_code == 400 and r.json()["codigo"] == "sin_archivo"
    r = api_admin.post(URL + "?modo=sync", _pdf(b"esto no es un pdf"), format="multipart")
    assert r.status_code == 400 and r.json()["codigo"] == "pdf_invalido"


def test_no_es_rut_da_422(api_admin, monkeypatch):
    def _no_es(ruta):
        raise NoEsRutError("el documento no parece un formulario RUT de la DIAN")

    monkeypatch.setattr(trabajos, "digest_ruta", _no_es)
    r = api_admin.post(URL + "?modo=sync", _pdf(), format="multipart")
    assert r.status_code == 422 and r.json()["codigo"] == "no_es_rut"


def test_ocr_no_disponible_da_503(api_admin, monkeypatch):
    def _sin_ocr(ruta):
        raise OcrNoDisponibleError("no existe el entorno de OCR")

    monkeypatch.setattr(trabajos, "digest_ruta", _sin_ocr)
    r = api_admin.post(URL + "?modo=sync", _pdf(), format="multipart")
    assert r.status_code == 503 and r.json()["codigo"] == "ocr_no_disponible"


def test_modo_async_encola_y_se_consulta(api_admin, settings):
    # Celery en modo eager (tests): el trabajo termina dentro del POST y el GET ya trae el resultado.
    r = api_admin.post(URL, _pdf(), format="multipart")
    assert r.status_code == 202
    job_id = r.json()["id"]
    estado = api_admin.get(f"{URL}{job_id}/")
    assert estado.status_code == 200 and estado.json()["estado"] == "LISTO"
    assert estado.json()["datos"]["identificacion"]["dv"] == 1
    assert api_admin.get(f"{URL}{job_id}/?formato=csv")["Content-Type"].startswith("text/csv")


def test_trabajo_ajeno_o_inexistente_da_404(api_admin, api_operador):
    job_id = api_admin.post(URL, _pdf(), format="multipart").json()["id"]
    assert api_operador.get(f"{URL}{job_id}/").status_code == 404  # otro usuario no ve el trabajo
    assert api_admin.get(f"{URL}00000000-0000-0000-0000-000000000000/").status_code == 404


def test_sin_cola_responde_503(api_admin, monkeypatch):
    def _sin_broker(*a, **k):
        raise ConnectionError("broker caido")

    monkeypatch.setattr("apps.core.api.rut.digest_rut_task.delay", _sin_broker)
    r = api_admin.post(URL, _pdf(), format="multipart")
    assert r.status_code == 503 and r.json()["codigo"] == "cola_no_disponible"


def test_el_pdf_temporal_se_borra(api_admin, monkeypatch):
    vistos = []
    original = trabajos.digest_ruta

    def _espia(ruta):
        vistos.append(Path(ruta))
        assert Path(ruta).exists()
        return original(ruta)

    monkeypatch.setattr(trabajos, "digest_ruta", _espia)
    api_admin.post(URL + "?modo=sync", _pdf(), format="multipart")
    assert vistos and not vistos[0].exists()


def test_el_worker_procesa_solo_con_lo_que_hay_en_la_cache(api_admin):
    """En Docker web y worker no comparten disco: el PDF viaja por la cache, no por una ruta de archivo."""
    from django.core.cache import cache

    job_id = trabajos.crear_trabajo(1, PDF)
    assert cache.get(f"rut_digest:pdf:{job_id}") == PDF
    trabajos.digest_rut_task(job_id)  # lo que ejecutaria el contenedor worker
    estado = cache.get(f"rut_digest:{job_id}")
    assert (
        estado["estado"] == "LISTO"
        and estado["resultado"]["datos"]["identificacion"]["nit"] == "901123299"
    )
    assert cache.get(f"rut_digest:pdf:{job_id}") is None  # el PDF no se conserva una vez leido


def test_si_el_pdf_expiro_el_trabajo_falla_con_404():
    from django.core.cache import cache

    job_id = trabajos.crear_trabajo(1, PDF)
    cache.delete(f"rut_digest:pdf:{job_id}")
    estado = trabajos.ejecutar(job_id)
    assert estado["estado"] == "FALLIDO" and estado["error"]["http"] == 404
