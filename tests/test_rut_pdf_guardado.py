"""El PDF del RUT queda guardado al momento de la lectura (control y soporte) y se vincula al guardar."""

import hashlib
import json
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.clientes.models import Cliente
from apps.core.models import ArchivoRut
from apps.empresa.models import Empresa
from apps.proveedores.models import Proveedor
from services.rut_digest import trabajos
from services.rut_digest.contracts import NoEsRutError
from services.rut_digest.parser_ocr import interpretar

DIGEST = "/api/v1/documentos/rut/digest/"
ARCHIVOS = "/api/v1/documentos/rut/archivos/"
FIXTURE = Path(__file__).parent / "fixtures" / "rut_sintel_ocr_pasada1.json"
POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"


@pytest.fixture(autouse=True)
def _digest_simulado(monkeypatch):
    paginas = json.loads(FIXTURE.read_text(encoding="utf-8"))["paginas"]
    monkeypatch.setattr(trabajos, "digest_ruta", lambda ruta: interpretar(paginas, None))


def _pdf(contenido=PDF, nombre="RUT SINTEL 2026.pdf"):
    return {"archivo": SimpleUploadedFile(nombre, contenido, content_type="application/pdf")}


@pytest.fixture
def rut():
    return json.loads(POC.read_text(encoding="utf-8"))


@pytest.mark.django_db
def test_la_lectura_guarda_el_pdf_con_su_huella(api_operador, usuario_operador):
    r = api_operador.post(DIGEST + "?modo=sync", _pdf(), format="multipart")
    assert r.status_code == 200
    registro = ArchivoRut.objects.get()
    assert r.json()["archivo_rut_uuid"] == str(registro.uuid)
    assert registro.sha256 == hashlib.sha256(PDF).hexdigest()
    assert registro.tamano == len(PDF) and registro.nombre_original == "RUT SINTEL 2026.pdf"
    assert registro.subido_por == usuario_operador
    assert registro.archivo.read() == PDF
    assert registro.entidad_tipo == ""  # aun sin vincular


@pytest.mark.django_db
def test_el_pdf_se_guarda_aunque_la_lectura_falle(api_admin, monkeypatch):
    def falla(ruta):
        raise NoEsRutError("no es un RUT")

    monkeypatch.setattr(trabajos, "digest_ruta", falla)
    r = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart")
    assert r.status_code == 422
    assert ArchivoRut.objects.count() == 1


@pytest.mark.django_db
def test_un_archivo_invalido_no_se_guarda(api_admin):
    r = api_admin.post(DIGEST + "?modo=sync", _pdf(b"no es un pdf"), format="multipart")
    assert r.status_code == 400
    assert ArchivoRut.objects.count() == 0


@pytest.mark.django_db
def test_cada_lectura_deja_su_registro(api_admin):
    api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart")
    api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart")
    assert ArchivoRut.objects.count() == 2
    assert ArchivoRut.objects.values("sha256").distinct().count() == 1


@pytest.mark.django_db
def test_el_alta_de_cliente_vincula_el_pdf(api_admin, rut):
    archivo = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart").json()
    r = api_admin.post(
        "/api/v1/clientes/desde-rut/",
        {"datos": rut, "archivo_rut_uuid": archivo["archivo_rut_uuid"]},
        format="json",
    )
    assert r.status_code == 201, r.content
    registro = ArchivoRut.objects.get()
    cliente = Cliente.objects.get(uuid=r.json()["uuid"])
    assert (registro.entidad_tipo, registro.entidad_ref) == ("CLIENTE", str(cliente.uuid))
    assert registro.vinculado_en is not None


@pytest.mark.django_db
def test_el_alta_de_proveedor_vincula_el_pdf(api_admin, rut):
    # El PoC trae la cedula enmascarada; un RUT real leido por el OCR trae `numero_identificacion`.
    rut["representantes"][0]["numero_identificacion"] = "12345678"
    archivo = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart").json()
    r = api_admin.post(
        "/api/v1/proveedores/desde-rut/",
        {
            "datos": rut,
            "archivo_rut_uuid": archivo["archivo_rut_uuid"],
            "ajustes": {"tipos_suministro": ["MATERIALES"]},
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    registro = ArchivoRut.objects.get()
    proveedor = Proveedor.objects.get(uuid=r.json()["uuid"])
    assert (registro.entidad_tipo, registro.entidad_ref) == ("PROVEEDOR", str(proveedor.uuid))


@pytest.mark.django_db
def test_el_alta_de_empresa_vincula_el_pdf(api_admin, rut):
    Empresa.objects.all().delete()
    archivo = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart").json()
    r = api_admin.post(
        "/api/v1/empresas/desde-rut/",
        {"datos": rut, "archivo_rut_uuid": archivo["archivo_rut_uuid"], "sincronizar": False},
        format="json",
    )
    assert r.status_code == 201, r.content
    registro = ArchivoRut.objects.get()
    assert (registro.entidad_tipo, registro.entidad_ref) == (
        "EMPRESA",
        str(Empresa.objects.get().pk),
    )


@pytest.mark.django_db
def test_un_uuid_desconocido_no_tumba_el_alta(api_admin, rut):
    r = api_admin.post(
        "/api/v1/clientes/desde-rut/",
        {"datos": rut, "archivo_rut_uuid": "00000000-0000-4000-8000-000000000000"},
        format="json",
    )
    assert r.status_code == 201


@pytest.mark.django_db
def test_descarga_y_consulta_por_entidad(api_admin, api_visor, rut):
    archivo = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart").json()
    uuid = archivo["archivo_rut_uuid"]
    cliente = api_admin.post(
        "/api/v1/clientes/desde-rut/", {"datos": rut, "archivo_rut_uuid": uuid}, format="json"
    ).json()

    r = api_admin.get(f"{ARCHIVOS}{uuid}/")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"
    assert b"".join(r.streaming_content) == PDF

    lista = api_admin.get(ARCHIVOS, {"entidad": "CLIENTE", "ref": cliente["uuid"]}).json()
    assert [a["uuid"] for a in lista] == [uuid]
    assert lista[0]["sha256"] == hashlib.sha256(PDF).hexdigest()

    assert api_visor.get(f"{ARCHIVOS}{uuid}/").status_code == 403
    assert api_visor.get(ARCHIVOS).status_code == 403
    assert api_admin.get(f"{ARCHIVOS}00000000-0000-4000-8000-000000000000/").status_code == 404


# --- Enlace "Ver RUT" en las fichas ----------------------------------------------------------------
@pytest.fixture
def con_rut(api_admin, rut):
    """Cliente, proveedor y empresa dados de alta desde el RUT, cada uno con su PDF vinculado."""
    rut["representantes"][0]["numero_identificacion"] = "12345678"
    ids = {}
    for modulo in ("clientes", "proveedores"):
        archivo = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart").json()
        r = api_admin.post(
            f"/api/v1/{modulo}/desde-rut/",
            {
                "datos": rut,
                "archivo_rut_uuid": archivo["archivo_rut_uuid"],
                # Solo el proveedor declara que suministra (el cliente no tiene ese campo).
                **(
                    {"ajustes": {"tipos_suministro": ["MATERIALES"]}}
                    if modulo == "proveedores"
                    else {}
                ),
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        ids[modulo] = r.json()["uuid"]
    archivo = api_admin.post(DIGEST + "?modo=sync", _pdf(), format="multipart").json()
    Empresa.objects.all().delete()
    r = api_admin.post(
        "/api/v1/empresas/desde-rut/",
        {"datos": rut, "archivo_rut_uuid": archivo["archivo_rut_uuid"], "sincronizar": False},
        format="json",
    )
    assert r.status_code == 201, r.content
    return ids


def _fichas(api, ids):
    html = {"Accept": "text/html"}
    return {
        "cliente": api.get(
            f"/api/v1/clientes/{ids['clientes']}/render-offcanvas/detalle/", headers=html
        ),
        "proveedor": api.get(
            f"/api/v1/proveedores/render-offcanvas/editar/?id={ids['proveedores']}", headers=html
        ),
        "empresa": api.get("/api/v1/empresas/gestor-offcanvas/"),
    }


@pytest.mark.django_db
def test_las_fichas_muestran_el_enlace_ver_rut(api_admin, con_rut):
    for nombre, r in _fichas(api_admin, con_rut).items():
        assert r.status_code == 200, (nombre, r.content[:300])
        html = r.content.decode()
        assert "Ver RUT (PDF)" in html and "/api/v1/documentos/rut/archivos/" in html, nombre


@pytest.mark.django_db
def test_visor_no_ve_el_enlace_ver_rut(api_visor, con_rut):
    for nombre, r in _fichas(api_visor, con_rut).items():
        if r.status_code == 200:
            assert "Ver RUT (PDF)" not in r.content.decode(), nombre
