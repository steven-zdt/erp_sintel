"""Certificado de Existencia y Representacion Legal: lectura, carga, aplicacion a la empresa y alineacion fiscal."""

import io
import json
from datetime import date
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from reportlab.pdfgen import canvas

from apps.empresa.models import CertificadoExistencia, Empresa
from apps.empresa.services import certificado_service
from apps.empresa.services.certificado_service import CertificadoExistenciaService
from services.camara_comercio import NoEsCertificadoError, PdfInvalidoError, leer_certificado
from services.camara_comercio.parser import _decimal, _fecha_iso

URL = "/api/v1/empresas/certificados-existencia/"
FIXTURE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "ccb_sintel_2026.json"
PDF_REAL = Path(__file__).resolve().parents[3] / "Camara_Comercio_2026.pdf"
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"


@pytest.fixture
def lectura():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def sintel(empresa):
    """La empresa de pruebas con el NIT del certificado de SINTEL."""
    empresa.nit, empresa.dv = "901123299", "1"
    empresa.save()
    return empresa


@pytest.fixture(autouse=True)
def _lectura_simulada(monkeypatch, lectura):
    """El PDF de prueba no es un certificado real: la lectura se reemplaza por la del certificado de SINTEL."""
    monkeypatch.setattr(certificado_service, "leer_certificado", lambda contenido: lectura)


def _subir(api, contenido=PDF, nombre="Camara_Comercio_2026.pdf", **extra):
    archivo = SimpleUploadedFile(nombre, contenido, content_type="application/pdf")
    return api.post(URL, {"archivo": archivo, **extra}, format="multipart")


# ------------------------------------------------------------------ lector
def test_helpers_de_formato_colombiano():
    assert _decimal("25.000.000,00") == "25000000.00"
    assert _decimal("$ 247.024.000") == "247024000"
    assert _decimal("") == ""
    assert _fecha_iso("el 10 de julio de 2026") == "2026-07-10"
    assert _fecha_iso("sin fecha") == ""


def test_el_lector_rechaza_lo_que_no_es_pdf():
    with pytest.raises(PdfInvalidoError):
        leer_certificado(b"esto no es un pdf")


def test_el_lector_rechaza_un_pdf_que_no_es_certificado():
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i in range(30):
        c.drawString(
            40, 800 - i * 20, f"Factura de venta numero {i} de un proveedor cualquiera de prueba"
        )
    c.save()
    with pytest.raises(NoEsCertificadoError):
        leer_certificado(buf.getvalue())


@pytest.mark.skipif(not PDF_REAL.exists(), reason="el PDF real no se versiona")
def test_el_lector_lee_el_certificado_real_de_sintel(lectura):
    real = leer_certificado(PDF_REAL.read_bytes())
    assert real == lectura
    d = real["datos"]
    assert (d["razon_social"], d["nit"], d["dv"], d["grupo_niif"]) == (
        "SINTEL TECNOLOGY SAS",
        "901123299",
        "1",
        "GRUPO_2",
    )
    assert d["representante_legal"]["documento"] == "80812739"
    assert d["matricula"] == {
        "numero": "02874836",
        "fecha": "2017-09-28",
        "ultimo_anio_renovado": 2026,
        "fecha_renovacion": "2026-03-31",
    }
    assert (
        d["capital"]["suscrito"]["valor"] == "25000000.00"
        and d["capital"]["pagado"]["valor"] == "0.00"
    )
    assert d["tamano_empresarial"] == "MICRO" and d["rit"]["fecha_inscripcion"] == "2022-03-10"
    assert real["advertencias"] == []


# ------------------------------------------------------------------ carga
@pytest.mark.django_db
def test_la_carga_guarda_el_pdf_y_la_lectura(api_admin, sintel, usuario_admin):
    r = _subir(api_admin)
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    cert = CertificadoExistencia.objects.get()
    assert (
        cuerpo["uuid"] == str(cert.uuid) and cuerpo["creado"] is True and cuerpo["vigente"] is True
    )
    assert cert.empresa == sintel and cert.subido_por == usuario_admin
    assert (
        str(cert.fecha_expedicion) == "2026-07-10" and cert.codigo_verificacion == "B26285224C1387"
    )
    assert cert.representante_legal_documento == "80812739" and cert.grupo_niif == "GRUPO_2"
    assert cert.archivo.read() == PDF and len(cert.sha256) == 64
    assert cert.aplicado_en is None  # solo se sube: aplicar es otro paso
    assert "alineacion" in cuerpo


@pytest.mark.django_db
def test_el_mismo_pdf_no_duplica(api_admin, sintel):
    assert _subir(api_admin).status_code == 201
    r = _subir(api_admin)
    assert r.status_code == 200 and r.json()["creado"] is False
    assert CertificadoExistencia.objects.count() == 1


@pytest.mark.django_db
def test_solo_se_acepta_el_certificado_de_esta_empresa(api_admin, empresa):
    """La empresa de pruebas tiene otro NIT: el certificado de SINTEL se rechaza y no se guarda."""
    r = _subir(api_admin)
    assert r.status_code == 422
    assert "901123299" in json.dumps(r.json()) and "900123456" in json.dumps(r.json())
    assert CertificadoExistencia.objects.count() == 0


@pytest.mark.django_db
def test_sin_empresa_configurada_se_pide_configurarla(api_admin):
    r = _subir(api_admin)
    assert r.status_code == 422 and "empresa" in r.json()


@pytest.mark.django_db
def test_cargar_y_aplicar_en_un_paso(api_admin, sintel):
    r = _subir(api_admin, aplicar="true")
    assert r.status_code == 201 and r.json()["cambios"]
    sintel.refresh_from_db()
    assert sintel.grupo_niif == "GRUPO_2" and sintel.matricula_mercantil == "02874836"
    assert CertificadoExistencia.objects.get().aplicado_en is not None


@pytest.mark.django_db
def test_un_archivo_que_no_es_pdf_responde_400(api_admin, sintel, monkeypatch):
    monkeypatch.undo()  # esta prueba usa el lector real
    r = _subir(api_admin, b"no es un pdf")
    assert r.status_code == 400 and r.json()["codigo"] == "pdf_invalido"


# ------------------------------------------------------------------ aplicar
@pytest.mark.django_db
def test_aplicar_copia_los_datos_certificados_a_la_empresa(api_admin, sintel):
    uuid = _subir(api_admin).json()["uuid"]
    r = api_admin.post(f"{URL}{uuid}/aplicar/")
    assert r.status_code == 200
    campos = {c["campo"] for c in r.json()["cambios"]}
    assert {
        "grupo_niif",
        "tamano_empresarial",
        "matricula_mercantil",
        "representante_legal_documento",
    } <= campos
    sintel.refresh_from_db()
    assert sintel.grupo_niif == "GRUPO_2" and sintel.tamano_empresarial == "MICRO"
    assert sintel.ultimo_anio_renovado == 2026 and sintel.fecha_inscripcion_rit == date(2022, 3, 10)
    assert (sintel.representante_legal_nombre, sintel.representante_legal_documento) == (
        "Christian Steven Dominguez Torres",
        "80812739",
    )
    assert sintel.representante_legal_desde == date(2025, 6, 11)
    # no toca lo que es del RUT: direccion y correos
    assert sintel.direccion == "Calle 1 # 2-3"
    # aplicar dos veces no cambia nada mas
    assert api_admin.post(f"{URL}{uuid}/aplicar/").json()["cambios"] == []


@pytest.mark.django_db
def test_aplicar_no_borra_lo_que_el_certificado_no_trae(sintel, lectura, usuario_admin):
    sintel.tamano_empresarial = "PEQUENA"
    sintel.save()
    lectura["datos"]["tamano_empresarial"] = ""
    cert, _ = CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    CertificadoExistenciaService.aplicar(cert)
    sintel.refresh_from_db()
    assert sintel.tamano_empresarial == "PEQUENA"


# ------------------------------------------------------------------ permisos
@pytest.mark.django_db
def test_permisos_por_rol(api_admin, api_operador, api_visor, client, sintel):
    uuid = _subir(api_admin).json()["uuid"]
    for ruta in (URL, f"{URL}{uuid}/", f"{URL}{uuid}/descargar/", f"{URL}alineacion/"):
        assert api_visor.get(ruta).status_code == 403, ruta
        assert api_operador.get(ruta).status_code == 200, ruta
        assert client.get(ruta).status_code in (401, 403), ruta
    assert _subir(api_operador, b"%PDF-otro").status_code == 403
    assert api_operador.post(f"{URL}{uuid}/aplicar/").status_code == 403
    assert api_visor.post(f"{URL}{uuid}/aplicar/").status_code == 403
    assert api_admin.delete(f"{URL}{uuid}/").status_code == 405  # el rastro no se borra


@pytest.mark.django_db
def test_descarga_el_pdf_guardado(api_admin, sintel):
    uuid = _subir(api_admin).json()["uuid"]
    r = api_admin.get(f"{URL}{uuid}/descargar/")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"
    assert b"".join(r.streaming_content) == PDF


@pytest.mark.django_db
def test_el_listado_trae_el_mas_reciente_primero(api_admin, sintel, lectura, usuario_admin):
    CertificadoExistenciaService.registrar(PDF, "uno.pdf", usuario_admin)
    lectura["datos"]["fecha_expedicion"] = "2026-09-01"
    CertificadoExistenciaService.registrar(PDF + b"2", "dos.pdf", usuario_admin)
    filas = api_admin.get(URL).json()
    filas = filas.get("results", filas)
    assert [f["fecha_expedicion"] for f in filas] == ["2026-09-01", "2026-07-10"]
    assert [f["vigente"] for f in filas] == [True, False]


# ------------------------------------------------------------------ alineacion fiscal
def _por_codigo(resultado):
    return {i["codigo"]: i for i in resultado["items"]}


@pytest.mark.django_db
def test_sin_certificado_la_alineacion_alerta(sintel):
    r = CertificadoExistenciaService.alineacion()
    assert r["estado"] == "ALERTA" and _por_codigo(r)["certificado"]["estado"] == "ALERTA"


@pytest.mark.django_db
def test_vigencia_del_certificado(sintel, usuario_admin):
    CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    v = lambda hoy: _por_codigo(CertificadoExistenciaService.alineacion(hoy))["vigencia"]["estado"]  # noqa: E731
    assert v(date(2026, 7, 20)) == "OK"
    assert v(date(2026, 8, 20)) == "AVISO"  # 41 dias: mas de 30
    assert v(date(2026, 10, 26)) == "ALERTA"  # 108 dias: ya no se puede verificar


@pytest.mark.django_db
def test_renovacion_de_la_matricula(sintel, usuario_admin):
    CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    m = lambda hoy: _por_codigo(CertificadoExistenciaService.alineacion(hoy))["matricula"]  # noqa: E731
    assert m(date(2026, 10, 26))["estado"] == "OK"
    assert m(date(2027, 2, 10))["estado"] == "AVISO"  # antes del 31 de marzo
    assert m(date(2027, 5, 2))["estado"] == "ALERTA"  # vencida


@pytest.mark.django_db
def test_representante_legal_contra_el_rut(sintel, usuario_admin):
    CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    rep = lambda: _por_codigo(CertificadoExistenciaService.alineacion())["representante"]  # noqa: E731
    assert rep()["estado"] == "AVISO"  # el RUT aun no trae representante
    sintel.representante_legal_nombre, sintel.representante_legal_documento = "Otra Persona", "1111"
    sintel.save()
    assert rep()["estado"] == "ALERTA"
    sintel.representante_legal_documento = "80.812.739"
    sintel.save()
    assert rep()["estado"] == "OK"


@pytest.mark.django_db
def test_cruce_de_direccion_y_actividad_con_el_rut(sintel, usuario_admin):
    CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    sintel.ciiu_principal = "4321"
    sintel.save()
    r = _por_codigo(CertificadoExistenciaService.alineacion())
    assert r["direccion"]["estado"] == "AVISO"  # "Calle 1 # 2-3" vs la de la Camara
    assert r["ciiu"]["estado"] == "ALERTA"  # la actividad principal difiere
    sintel.ciiu_principal = "8020"
    sintel.direccion = "CALLE 30 SUR # 68D 23"
    sintel.save()
    r = _por_codigo(CertificadoExistenciaService.alineacion())
    assert "direccion" not in r and r["ciiu"]["estado"] in ("OK", "AVISO")


@pytest.mark.django_db
def test_marco_contable_grupo_niif_y_tamano(sintel, usuario_admin):
    cert, _ = CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    r = _por_codigo(CertificadoExistenciaService.alineacion())
    assert r["grupo_niif"]["estado"] == "AVISO"  # aun no aplicado a la empresa
    assert (
        r["niif_tamano"]["estado"] == "AVISO"
    )  # microempresa en Grupo 2: confirmar con el contador
    CertificadoExistenciaService.aplicar(cert)
    assert _por_codigo(CertificadoExistenciaService.alineacion())["grupo_niif"]["estado"] == "OK"


@pytest.mark.django_db
def test_responsabilidades_fiscales_contra_la_contabilidad(sintel, usuario_admin):
    """Las responsabilidades del RUT exigen sus cuentas: sin PUC sembrado es ALERTA; con el, OK."""
    from django.core.management import call_command

    from apps.contabilidad.models import CuentaContable

    CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)
    sintel.responsabilidades_rut = "07,09,42,47,48,52"
    sintel.regimen_tributario, sintel.es_retenedor, sintel.responsable_iva = "SIMPLE", True, True
    sintel.save()
    assert _por_codigo(CertificadoExistenciaService.alineacion())["catalogo"]["estado"] == "ALERTA"

    call_command("seed_cuentas_puc_pymes", verbosity=0)
    assert CuentaContable.objects.exists()
    r = _por_codigo(CertificadoExistenciaService.alineacion(date(2026, 7, 20)))
    for codigo in ("iva", "retenciones", "simple", "ica"):
        assert r[codigo]["estado"] == "OK", codigo
    assert r["obligado_contabilidad"]["estado"] == "OK" and r["facturador"]["estado"] == "OK"
    assert r["reglas"]["estado"] == "ALERTA"  # no se sembraron reglas ni periodos en esta prueba
    assert r["periodos"]["estado"] == "ALERTA"


@pytest.mark.django_db
def test_la_alineacion_por_api(api_admin, sintel):
    _subir(api_admin)
    r = api_admin.get(f"{URL}alineacion/")
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["estado"] in ("OK", "AVISO", "ALERTA") and cuerpo["items"]
    assert {i["area"] for i in cuerpo["items"]} >= {"Legal", "Contable"}
    assert Empresa.get_solo().pk == sintel.pk


# ------------------------------------------------------------------ interfaz
@pytest.mark.django_db
def test_la_pestana_existencia_aparece_segun_el_rol(
    client, sintel, usuario_admin, usuario_operador, usuario_visor
):
    pagina = {}
    for nombre, usuario in (
        ("admin", usuario_admin),
        ("operador", usuario_operador),
        ("visor", usuario_visor),
    ):
        client.force_login(usuario)
        pagina[nombre] = client.get("/").content.decode()
    assert "subtab-existencia" in pagina["admin"] and "data-cert-subir" in pagina["admin"]
    assert "subtab-existencia" in pagina["operador"] and "data-cert-subir" not in pagina["operador"]
    assert "subtab-existencia" not in pagina["visor"] and "data-cert-root" not in pagina["visor"]


@pytest.mark.django_db
def test_editar_empresa_pide_el_certificado(api_admin, api_visor, sintel):
    html = api_admin.get("/api/v1/empresas/gestor-offcanvas/").content.decode()
    assert 'data-cert-modo="form"' in html and "data-cert-subir" in html
    assert (
        "data-cert-root" not in api_visor.get("/api/v1/empresas/gestor-offcanvas/").content.decode()
    )


# ------------------------------------------------------------------ actualizar: ver que cambia antes de aplicar
POC = Path(__file__).resolve().parents[3] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.mark.django_db
def test_cambios_propuestos_antes_de_aplicar(api_admin, sintel):
    uuid = _subir(api_admin).json()["uuid"]
    r = api_admin.get(f"{URL}{uuid}/cambios/")
    assert r.status_code == 200
    propuestos = {c["campo"]: c for c in r.json()["propuestos"]}
    assert propuestos["grupo_niif"]["despues"] == "Grupo 2 (NIIF para Pymes)"
    assert (
        propuestos["grupo_niif"]["etiqueta"] == "Grupo NIIF"
        and propuestos["grupo_niif"]["antes"] == "—"
    )
    assert propuestos["fecha_matricula"]["despues"] == "28/09/2017"  # fechas legibles
    sintel.refresh_from_db()
    assert sintel.grupo_niif == ""  # solo era una vista previa: no se toco la empresa
    api_admin.post(f"{URL}{uuid}/aplicar/")
    assert api_admin.get(f"{URL}{uuid}/cambios/").json()["propuestos"] == []


@pytest.mark.django_db
def test_la_carga_trae_los_cambios_propuestos(api_admin, sintel):
    cuerpo = _subir(api_admin).json()
    assert {c["campo"] for c in cuerpo["cambios_propuestos"]} >= {
        "grupo_niif",
        "matricula_mercantil",
    }
    assert cuerpo["cambios_vs_anterior"] == {"anterior": None, "cambios": []}


@pytest.mark.django_db
def test_un_certificado_nuevo_muestra_que_cambio_frente_al_anterior(api_admin, sintel, lectura):
    _subir(api_admin)
    nuevo = json.loads(json.dumps(lectura))
    nuevo["datos"]["fecha_expedicion"] = "2027-04-05"
    nuevo["datos"]["matricula"]["ultimo_anio_renovado"] = 2027
    nuevo["datos"]["matricula"]["fecha_renovacion"] = "2027-03-20"
    nuevo["datos"]["capital"]["pagado"]["valor"] = "25000000.00"
    nuevo["datos"]["representante_legal"] = {
        "cargo": "Representante Legal",
        "nombre": "Ana Perez",
        "tipo_documento": "CC",
        "documento": "1000",
    }
    certificado_service.leer_certificado = lambda contenido: (
        nuevo
    )  # el autouse lo restaura en cada prueba
    cuerpo = _subir(api_admin, PDF + b"nuevo", nombre="Camara_2027.pdf").json()
    antes_despues = {
        c["etiqueta"]: (c["antes"], c["despues"]) for c in cuerpo["cambios_vs_anterior"]["cambios"]
    }
    assert antes_despues["Último año renovado"] == ("2026", "2027")
    assert antes_despues["Fecha de renovación"] == ("31/03/2026", "20/03/2027")
    assert antes_despues["Capital pagado"] == ("0.00", "25000000.00")
    assert antes_despues["Representante legal"] == (
        "Christian Steven Dominguez Torres",
        "Ana Perez",
    )
    assert "Razón social" not in antes_despues  # lo que no cambio no aparece
    assert cuerpo["cambios_vs_anterior"]["anterior"] is not None
    assert cuerpo["vigente"] is True


@pytest.mark.django_db
def test_la_alineacion_avisa_del_certificado_sin_aplicar(api_admin, sintel):
    uuid = _subir(api_admin).json()["uuid"]
    r = _por_codigo(api_admin.get(f"{URL}alineacion/").json())
    assert r["certificado_sin_aplicar"]["estado"] == "AVISO"
    doc = api_admin.get(f"{URL}alineacion/").json()["documentos"]["certificado"]
    assert doc["uuid"] == uuid and doc["cambios_pendientes"] > 0 and doc["aplicado_en"] is None
    api_admin.post(f"{URL}{uuid}/aplicar/")
    r = _por_codigo(api_admin.get(f"{URL}alineacion/").json())
    assert "certificado_sin_aplicar" not in r
    assert (
        api_admin.get(f"{URL}alineacion/").json()["documentos"]["certificado"]["cambios_pendientes"]
        == 0
    )


@pytest.mark.django_db
def test_el_estado_del_rut_en_la_alineacion(sintel, usuario_admin):
    from django.utils import timezone

    from apps.core.models import ArchivoRut

    CertificadoExistenciaService.registrar(PDF, "c.pdf", usuario_admin)

    def codigo(hoy=None):
        return _por_codigo(CertificadoExistenciaService.alineacion(hoy))["rut_actualizado"]

    assert codigo()["estado"] == "AVISO"  # nunca se cargo el RUT
    assert CertificadoExistenciaService.alineacion()["documentos"]["rut"]["cargado"] is False
    sintel.rut_verificado_en = timezone.now()
    sintel.save()
    assert codigo()["estado"] == "OK"
    assert (
        codigo(timezone.localdate().replace(year=timezone.localdate().year + 2))["estado"]
        == "AVISO"
    )  # >1 ano
    archivo = ArchivoRut.objects.create(
        nombre_original="RUT.pdf",
        sha256="a" * 64,
        tamano=3,
        entidad_tipo="EMPRESA",
        entidad_ref=str(sintel.pk),
    )
    rut = CertificadoExistenciaService.alineacion()["documentos"]["rut"]
    assert rut["dias"] == 0 and [a["uuid"] for a in rut["archivos"]] == [str(archivo.uuid)]


@pytest.mark.django_db
def test_vista_previa_de_actualizar_la_empresa_con_un_rut(api_admin, api_visor, sintel):
    datos = json.loads(POC.read_text(encoding="utf-8"))
    r = api_admin.post("/api/v1/empresas/rut-cambios/", {"datos": datos}, format="json")
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    cambios = {c["campo"]: c for c in cuerpo["cambios"]}
    assert cuerpo["existe"] is True
    assert cambios["direccion"] == {
        "campo": "direccion",
        "etiqueta": "Dirección",
        "antes": "Calle 1 # 2-3",
        "despues": "CL 30 A SUR 68 D 20",
    }
    assert cambios["ciiu_principal"]["despues"] == "8020"
    assert "nit" not in cambios  # el NIT de la empresa ya es el del RUT
    sintel.refresh_from_db()
    assert (
        sintel.direccion == "Calle 1 # 2-3" and sintel.rut_verificado_en is None
    )  # no guarda nada
    assert (
        api_visor.post("/api/v1/empresas/rut-cambios/", {"datos": datos}, format="json").status_code
        == 403
    )


@pytest.mark.django_db
def test_la_vista_previa_rechaza_un_rut_invalido_y_ajustes_ajenos(api_admin, sintel):
    datos = json.loads(POC.read_text(encoding="utf-8"))
    datos["identificacion"]["dv"] = 9  # el DV real es 1
    assert (
        api_admin.post("/api/v1/empresas/rut-cambios/", {"datos": datos}, format="json").status_code
        == 422
    )
    datos = json.loads(POC.read_text(encoding="utf-8"))
    r = api_admin.post(
        "/api/v1/empresas/rut-cambios/",
        {"datos": datos, "ajustes": {"owner_email": "x@y.co"}},
        format="json",
    )
    assert r.status_code in (400, 422)


@pytest.mark.django_db
def test_sin_cambios_cuando_la_empresa_ya_tiene_ese_rut(api_admin, sintel):
    datos = json.loads(POC.read_text(encoding="utf-8"))
    api_admin.post(
        "/api/v1/empresas/desde-rut/",
        {"datos": datos, "sobrescribir": True, "sincronizar": False},
        format="json",
    )
    r = api_admin.post("/api/v1/empresas/rut-cambios/", {"datos": datos}, format="json")
    assert r.status_code == 200 and r.json()["cambios"] == []


@pytest.mark.django_db
def test_rut_nuevo_avisa_el_efecto_en_los_recibos_dian(api_admin, sintel):
    """Plan DIAN 2.5: si el RUT cambia el regimen, el CIIU o las responsabilidades, la vista previa lo explica."""
    datos = json.loads(POC.read_text(encoding="utf-8"))
    api_admin.post(
        "/api/v1/empresas/desde-rut/",
        {"datos": datos, "sobrescribir": True, "sincronizar": False},
        format="json",
    )
    # mismo RUT: sin avisos
    r = api_admin.post("/api/v1/empresas/rut-cambios/", {"datos": datos}, format="json")
    assert r.json()["avisos_tributarios"] == []

    # RUT nuevo: sin la responsabilidad 47, otro CIIU principal, otra secundaria y deja de ser retenedor
    datos["responsabilidades"] = [
        x for x in datos["responsabilidades"] if x["codigo"] not in ("47", "07", "09")
    ]
    datos["actividades_economicas"]["principal"]["ciiu"] = "6201"
    datos["actividades_economicas"]["secundaria"]["ciiu"] = "6202"
    r = api_admin.post("/api/v1/empresas/rut-cambios/", {"datos": datos}, format="json")
    assert r.status_code == 200, r.content
    avisos = {a["codigo"]: a for a in r.json()["avisos_tributarios"]}
    assert set(avisos) == {
        "sale_del_simple",
        "ciiu_principal",
        "ciiu_secundarias",
        "agente_retenedor",
    }
    assert "8020 → 6201" in avisos["ciiu_principal"]["detalle"]
    assert "F-2593" in avisos["sale_del_simple"]["detalle"]
    sintel.refresh_from_db()
    assert sintel.regimen_tributario == "SIMPLE"  # la vista previa no guarda
