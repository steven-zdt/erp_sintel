"""POST /api/v1/proveedores/desde-rut/: crear/actualizar proveedores con el resultado normalizado del RUT."""

import copy
import json
from pathlib import Path

import pytest

from apps.proveedores.models import Proveedor
from tests.datos_privados import leer_json

URL = "/api/v1/proveedores/desde-rut/"
POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.fixture
def rut():
    """El PoC guarda la cedula enmascarada; un RUT real leido por el OCR trae `numero_identificacion`."""
    datos = leer_json(POC)
    rep = datos["representantes"][0]
    rep["numero_identificacion"] = "12345678"
    return datos


def _post(api, rut, **extra):
    # Lo que se le compra al proveedor es obligatorio al darlo de alta (no sale del RUT).
    ajustes = {"tipos_suministro": ["MATERIALES"], **(extra.pop("ajustes", None) or {})}
    return api.post(URL, {"datos": rut, "ajustes": ajustes, **extra}, format="json")


@pytest.mark.django_db
def test_crea_el_proveedor_con_los_datos_del_rut(api_admin, rut):
    r = _post(api_admin, rut)
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    assert cuerpo["creado"] is True and cuerpo["numero_documento"] == "901123299"
    assert cuerpo["digito_verificacion"] == "1" and cuerpo["actividad_economica_ciiu"] == "8020"

    p = Proveedor.objects.get(uuid=cuerpo["uuid"])
    assert p.tipo_documento == "NIT" and p.tipo_persona == "JURIDICA"
    assert p.razon_social == "SINTEL TECNOLOGY SAS" and p.regimen_tributario == "SIMPLE"
    assert p.responsable_iva is True and p.gran_contribuyente is False and p.autoretenedor is False
    assert p.es_retenedor is True and p.departamento == "Bogota D.C." and p.ciudad == "Bogota, D.C."
    assert (
        p.email_contacto == "facturacionsintelsas@gmail.com"
        and p.direccion == "CL 30 A SUR 68 D 20"
    )
    assert p.rut_verificado_en is not None and p.datos_rut["identificacion"]["dv"] == 1


@pytest.mark.django_db
def test_el_representante_legal_sale_del_rut(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    rep = Proveedor.objects.get(uuid=uuid).representantes.get()
    assert rep.es_principal and rep.tipo_documento == "CC" and rep.numero_documento == "12345678"
    assert (
        rep.nombre_completo == "Christian Steven Dominguez Torres"
        and rep.cargo == "Representante Legal"
    )
    assert (
        rep.email_contacto == "facturacionsintelsas@gmail.com"
    )  # el RUT no trae el correo del representante


@pytest.mark.django_db
def test_el_representante_del_formulario_manda(api_admin, rut):
    representante = {
        "tipo_documento": "CE",
        "numero_documento": "99887766",
        "nombre_completo": "Ana Gomez",
        "email_contacto": "ana@sintel.co",
        "cargo": "Gerente",
    }
    uuid = _post(api_admin, rut, representante=representante).json()["uuid"]
    rep = Proveedor.objects.get(uuid=uuid).representantes.get()
    assert (rep.tipo_documento, rep.numero_documento, rep.nombre_completo) == (
        "CE",
        "99887766",
        "Ana Gomez",
    )


@pytest.mark.django_db
def test_persona_juridica_sin_cedula_del_representante_se_rechaza(api_admin, rut):
    del rut["representantes"][0]["numero_identificacion"]
    r = _post(api_admin, rut)
    assert r.status_code == 422 and "representante" in json.dumps(r.json()).lower()
    assert not Proveedor.objects.filter(numero_documento="901123299").exists()  # nada a medias
    # el formulario puede completar lo que el RUT no trae
    ok = _post(api_admin, rut, representante={"numero_documento": "555", "nombre_completo": "Luis"})
    assert ok.status_code == 201


@pytest.mark.django_db
def test_si_ya_existe_responde_409_con_el_uuid(api_admin, rut):
    primero = _post(api_admin, rut).json()["uuid"]
    r = _post(api_admin, rut)
    assert r.status_code == 409
    assert r.json()["codigo"] == "proveedor_existente" and r.json()["uuid"] == primero
    assert Proveedor.objects.filter(numero_documento="901123299").count() == 1


@pytest.mark.django_db
def test_sobrescribir_actualiza_sin_tocar_los_representantes(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    nuevo = copy.deepcopy(rut)
    nuevo["ubicacion"]["telefono_1"] = "3000000000"
    r = _post(
        api_admin, nuevo, sobrescribir=True, ajustes={"banco": "Bancolombia", "plazo_pago_dias": 45}
    )
    assert r.status_code == 200 and r.json()["creado"] is False and r.json()["uuid"] == uuid
    p = Proveedor.objects.get(uuid=uuid)
    assert (
        p.telefono_contacto == "3000000000" and p.banco == "Bancolombia" and p.plazo_pago_dias == 45
    )
    assert p.representantes.count() == 1


@pytest.mark.django_db
def test_ajustes_validos_e_invalidos(api_admin, rut):
    r = _post(
        api_admin,
        rut,
        ajustes={
            "nombre_comercial": "Sintel",
            "regimen_tributario": "ORDINARIO",
            "autoretenedor": True,
        },
    )
    assert r.status_code == 201
    p = Proveedor.objects.get(uuid=r.json()["uuid"])
    assert (p.nombre_comercial, p.regimen_tributario, p.autoretenedor) == (
        "Sintel",
        "ORDINARIO",
        True,
    )
    assert (
        _post(api_admin, rut, ajustes={"numero_documento": "1"}).status_code == 422
    )  # el NIT sale del RUT
    assert _post(api_admin, rut, ajustes={"regimen_tributario": "X"}).status_code == 422


@pytest.mark.django_db
def test_rut_invalido_da_422(api_admin, rut):
    malo = copy.deepcopy(rut)
    malo["identificacion"]["dv"] = 5
    r = _post(api_admin, malo)
    assert r.status_code == 422 and "DV" in json.dumps(r.json())
    assert not Proveedor.objects.filter(numero_documento="901123299").exists()
    assert api_admin.post(URL, {}, format="json").status_code in (400, 422)  # falta `datos`


@pytest.mark.django_db
def test_solo_admin_crea(api_operador, api_visor, rut):
    assert _post(api_operador, rut).status_code == 403
    assert _post(api_visor, rut).status_code == 403


@pytest.mark.django_db
def test_el_detalle_expone_el_rut_en_solo_lectura(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    detalle = api_admin.get(f"/api/v1/proveedores/{uuid}/").json()
    assert (
        detalle["datos_rut"]["identificacion"]["nit"] == "901123299"
        and detalle["rut_verificado_en"]
    )
    r = api_admin.patch(
        f"/api/v1/proveedores/{uuid}/", {"datos_rut": {}, "rut_verificado_en": None}, format="json"
    )
    assert r.status_code == 200
    assert (
        Proveedor.objects.get(uuid=uuid).datos_rut["identificacion"]["nit"] == "901123299"
    )  # PATCH no lo escribe


@pytest.mark.django_db
def test_el_digest_devuelve_la_sugerencia_para_proveedores(api_admin, rut, monkeypatch):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from services.rut_digest import trabajos
    from services.rut_digest.contracts import EstadoDigest, ResultadoRut

    monkeypatch.setattr(
        trabajos, "digest_ruta", lambda ruta: ResultadoRut(rut, EstadoDigest.REQUIERE_REVISION)
    )
    pdf = SimpleUploadedFile("rut.pdf", b"%PDF-1.7 x", content_type="application/pdf")
    r = api_admin.post(
        "/api/v1/documentos/rut/digest/?modo=sync", {"archivo": pdf}, format="multipart"
    )
    sug = r.json()["sugerencia_proveedor"]
    assert (
        sug["proveedor"]["numero_documento"] == "901123299"
        and sug["proveedor"]["digito_verificacion"] == "1"
    )
    assert (
        sug["proveedor"]["responsable_iva"] is True
        and sug["proveedor"]["actividad_economica_ciiu"] == "8020"
    )
    assert sug["representante"]["numero_documento"] == "12345678"
    assert sug["representante"]["tipo_documento"] == "CC" and sug["ciiu_principal"] == "8020"


@pytest.mark.django_db
def test_el_formulario_de_nuevo_proveedor_trae_cargar_rut(api_admin, rut, monkeypatch):
    """El formulario de crear incluye "Cargar RUT"; el de editar no. (RUT_DUMP_HTML guarda el HTML para pruebas de JS.)"""
    import os

    r = api_admin.get("/api/v1/proveedores/render-offcanvas/crear/", HTTP_ACCEPT="text/html")
    assert r.status_code == 200
    html = r.content.decode()
    for ident in ("rut-archivo", "btn-leer-rut", "rut-estado", "rut-revision", "btn-quitar-rut"):
        assert f'id="{ident}"' in html, ident
    assert (
        'id="proveedor-numero_documento"' in html
        and 'id="representante-juridica-numero_documento"' in html
    )
    if os.environ.get("RUT_DUMP_HTML"):
        Path(os.environ["RUT_DUMP_HTML"]).write_text(html, encoding="utf-8")

    uuid = _post(api_admin, rut).json()["uuid"]
    editar = api_admin.get(
        f"/api/v1/proveedores/render-offcanvas/editar/?id={uuid}", HTTP_ACCEPT="text/html"
    )
    assert editar.status_code == 200 and 'id="rut-archivo"' not in editar.content.decode()
