"""POST /api/v1/clientes/desde-rut/: crear/actualizar clientes con el resultado normalizado del RUT."""

import copy
import json
from pathlib import Path

import pytest

from apps.clientes.models import Cliente

URL = "/api/v1/clientes/desde-rut/"
POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.fixture
def rut():
    return json.loads(POC.read_text(encoding="utf-8"))


def _post(api, rut, **extra):
    return api.post(URL, {"datos": rut, **extra}, format="json")


@pytest.mark.django_db
def test_crea_cliente_con_los_datos_del_rut(api_admin, rut):
    r = _post(api_admin, rut)
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    assert cuerpo["creado"] is True and cuerpo["numero_documento"] == "901123299"
    assert cuerpo["regimen_tributario"] == "SIMPLE" and cuerpo["ciiu_principal"] == "8020"

    c = Cliente.objects.get(uuid=cuerpo["uuid"])
    assert c.tipo_documento == "NIT" and c.tipo_persona == "JURIDICA"
    assert c.razon_social == "SINTEL TECNOLOGY SAS" and c.nombre_comercial == "SINTEL TECNOLOGY SAS"
    assert c.email == "facturacionsintelsas@gmail.com" and c.telefono == "3196561797"
    assert c.es_retenedor is True and c.rut_verificado_en is not None
    assert c.datos_rut["identificacion"]["dv"] == 1
    assert len(c.datos_rut["responsabilidades"]) == 8


@pytest.mark.django_db
def test_agrega_el_representante_legal_como_contacto(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    contacto = Cliente.objects.get(uuid=uuid).contactos.get()
    assert contacto.es_representante_legal and contacto.is_principal
    assert contacto.nombre_completo == "Christian Steven Dominguez Torres"
    assert contacto.cargo == "Representante legal"
    assert (
        contacto.email == "facturacionsintelsas@gmail.com"
    )  # el RUT no trae correo del representante


@pytest.mark.django_db
def test_sin_representante_si_se_pide(api_admin, rut):
    uuid = _post(api_admin, rut, crear_representante=False).json()["uuid"]
    assert Cliente.objects.get(uuid=uuid).contactos.count() == 0


@pytest.mark.django_db
def test_si_ya_existe_responde_409_con_el_uuid(api_admin, rut):
    primero = _post(api_admin, rut).json()["uuid"]
    r = _post(api_admin, rut)
    assert r.status_code == 409
    assert r.json()["codigo"] == "cliente_existente" and r.json()["uuid"] == primero
    assert Cliente.objects.filter(numero_documento="901123299").count() == 1


@pytest.mark.django_db
def test_detecta_el_cliente_existente_guardado_con_dv(api_admin, rut):
    Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="901123299-1",
        razon_social="Antiguo",
        regimen_tributario="ORDINARIO",
    )
    assert _post(api_admin, rut).status_code == 409


@pytest.mark.django_db
def test_sobrescribir_actualiza_sin_tocar_contactos_ni_otros_campos(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    c = Cliente.objects.get(uuid=uuid)
    c.observaciones = "nota del usuario"
    c.save()
    nuevo = copy.deepcopy(rut)
    nuevo["ubicacion"]["telefono_1"] = "3000000000"
    r = _post(api_admin, nuevo, sobrescribir=True)
    assert r.status_code == 200 and r.json()["creado"] is False and r.json()["uuid"] == uuid
    c.refresh_from_db()
    assert c.telefono == "3000000000" and c.observaciones == "nota del usuario"
    assert c.contactos.count() == 1


@pytest.mark.django_db
def test_ajustes_del_usuario(api_admin, rut):
    r = _post(
        api_admin, rut, ajustes={"nombre_comercial": "Sintel", "regimen_tributario": "ORDINARIO"}
    )
    assert r.status_code == 201
    c = Cliente.objects.get(uuid=r.json()["uuid"])
    assert c.nombre_comercial == "Sintel" and c.regimen_tributario == "ORDINARIO"
    assert (
        _post(api_admin, rut, ajustes={"numero_documento": "123"}).status_code == 422
    )  # el NIT sale del RUT
    assert _post(api_admin, rut, ajustes={"regimen_tributario": "X"}).status_code == 422


@pytest.mark.django_db
def test_rut_invalido_da_422(api_admin, rut):
    malo = copy.deepcopy(rut)
    malo["identificacion"]["dv"] = 5
    r = _post(api_admin, malo)
    assert r.status_code == 422 and "DV" in json.dumps(r.json())
    assert not Cliente.objects.filter(numero_documento="901123299").exists()
    assert api_admin.post(URL, {}, format="json").status_code in (400, 422)  # falta `datos`


@pytest.mark.django_db
def test_solo_admin_crea(api_operador, api_visor, rut):
    assert _post(api_operador, rut).status_code == 403
    assert _post(api_visor, rut).status_code == 403


@pytest.mark.django_db
def test_el_detalle_expone_el_rut_y_los_campos_sueltos_se_corrigen(api_admin, rut):
    uuid = _post(api_admin, rut).json()["uuid"]
    detalle = api_admin.get(f"/api/v1/clientes/{uuid}/").json()
    assert (
        detalle["ciiu_principal"] == "8020"
        and detalle["datos_rut"]["identificacion"]["nit"] == "901123299"
    )
    r = api_admin.patch(
        f"/api/v1/clientes/{uuid}/", {"ciiu_principal": "1111", "datos_rut": {}}, format="json"
    )
    assert r.status_code == 200
    c = Cliente.objects.get(uuid=uuid)
    assert c.ciiu_principal == "1111"  # campo suelto del formulario: se corrige
    assert (
        c.datos_rut["identificacion"]["nit"] == "901123299"
    )  # el RUT completo no se escribe por PATCH


@pytest.mark.django_db
def test_crea_cliente_con_todos_los_campos_del_rut(api_admin, rut):
    c = Cliente.objects.get(uuid=_post(api_admin, rut).json()["uuid"])
    assert c.digito_verificacion == "1" and c.departamento == "Bogota D.C."
    assert c.codigo_postal == "057" and c.telefono_alterno == ""
    assert (c.ciiu_principal, c.ciiu_secundario, c.otras_actividades_ciiu) == (
        "8020",
        "5820",
        "4321,4330",
    )
    assert c.responsable_iva is True and c.gran_contribuyente is False and c.autoretenedor is False


@pytest.mark.django_db
def test_ajustes_del_formulario_pisan_los_campos_del_rut(api_admin, rut):
    ajustes = {
        "ciiu_principal": "4321",
        "departamento": "Cundinamarca",
        "telefono_alterno": "6015550101",
    }
    c = Cliente.objects.get(uuid=_post(api_admin, rut, ajustes=ajustes).json()["uuid"])
    assert (c.ciiu_principal, c.departamento, c.telefono_alterno) == (
        "4321",
        "Cundinamarca",
        "6015550101",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "campo,valor",
    [
        ("ciiu_principal", "80"),
        ("ciiu_secundario", "abcd"),
        ("otras_actividades_ciiu", "4321,99"),
        ("digito_verificacion", "12"),
        ("codigo_postal", "11A"),
    ],
)
def test_campos_del_rut_se_validan_en_el_formulario_manual(api_admin, campo, valor):
    cuerpo = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": "800123456",
        "razon_social": "CTRL VALIDA SAS",
        "regimen_tributario": "ORDINARIO",
        campo: valor,
    }
    r = api_admin.post("/api/v1/clientes/", cuerpo, format="json")
    assert r.status_code in (400, 422) and campo in str(r.json()), r.content


@pytest.mark.django_db
def test_formulario_envia_ajustes_y_contactos(api_admin, rut):
    """Lo que manda el formulario de captura: valores revisados + lista completa de contactos."""
    contactos = [
        {
            "nombre_completo": "Ana Gomez",
            "cargo": "Gerente",
            "email": "ana@sintel.co",
            "telefono": "3001112233",
            "activo": True,
            "is_principal": True,
            "es_representante_legal": True,
        },
        {"nombre_completo": "Luis Perez", "email": "luis@sintel.co", "activo": True},
    ]
    ajustes = {
        "razon_social": "SINTEL TECNOLOGY S.A.S.",
        "observaciones": "Cliente estrategico",
        "aplica_retefuente": True,
        "retefuente_porcentaje": 2.5,
        "es_retenedor": True,
        "activo": True,
    }
    r = _post(api_admin, rut, ajustes=ajustes, contactos=contactos)
    assert r.status_code == 201, r.content
    c = Cliente.objects.get(uuid=r.json()["uuid"])
    assert c.razon_social == "SINTEL TECNOLOGY S.A.S." and c.observaciones == "Cliente estrategico"
    assert c.aplica_retefuente is True and float(c.retefuente_porcentaje) == 2.5
    assert sorted(c.contactos.values_list("nombre_completo", flat=True)) == [
        "Ana Gomez",
        "Luis Perez",
    ]
    assert c.contactos.filter(es_representante_legal=True).count() == 1
    assert c.datos_rut["identificacion"]["nit"] == "901123299"  # el RUT se conserva


@pytest.mark.django_db
def test_con_contactos_una_empresa_exige_representante_legal(api_admin, rut):
    sin_rep = [{"nombre_completo": "Luis Perez", "email": "luis@sintel.co", "activo": True}]
    r = _post(api_admin, rut, contactos=sin_rep)
    assert r.status_code == 422 and "representante" in json.dumps(r.json()).lower()
    assert not Cliente.objects.filter(
        numero_documento="901123299"
    ).exists()  # transaccion revertida


@pytest.mark.django_db
def test_el_formulario_de_nuevo_cliente_trae_cargar_rut(api_admin):
    """El offcanvas de crear incluye la seccion "Cargar RUT"; el de editar no."""
    r = api_admin.get("/api/v1/clientes/render-offcanvas/crear/", HTTP_ACCEPT="text/html")
    assert r.status_code == 200
    html = r.content.decode()
    for ident in ("rut-archivo", "btn-leer-rut", "rut-estado", "rut-revision", "btn-quitar-rut"):
        assert f'id="{ident}"' in html, ident
    assert 'accept="application/pdf,.pdf"' in html


@pytest.mark.django_db
def test_el_resultado_del_digest_incluye_la_sugerencia_para_el_formulario(api_admin, monkeypatch):
    from services.rut_digest import trabajos
    from services.rut_digest.contracts import EstadoDigest, ResultadoRut

    datos = json.loads(POC.read_text(encoding="utf-8"))
    monkeypatch.setattr(
        trabajos, "digest_ruta", lambda ruta: ResultadoRut(datos, EstadoDigest.REQUIERE_REVISION)
    )
    from django.core.files.uploadedfile import SimpleUploadedFile

    pdf = SimpleUploadedFile("rut.pdf", b"%PDF-1.7 x", content_type="application/pdf")
    r = api_admin.post(
        "/api/v1/documentos/rut/digest/?modo=sync", {"archivo": pdf}, format="multipart"
    )
    sug = r.json()["sugerencia_cliente"]
    assert sug["cliente"]["numero_documento"] == "901123299" and sug["dv"] == 1
    assert sug["cliente"]["regimen_tributario"] == "SIMPLE" and sug["ciiu_principal"] == "8020"
    assert sug["contacto_representante"]["nombre_completo"] == "Christian Steven Dominguez Torres"
    assert sug["contacto_representante"]["es_representante_legal"] is True


@pytest.mark.django_db
def test_el_dv_del_nit_no_se_pega_al_numero(api_admin):
    """Auditoria clientes #1: `900123456-8` guardaba el NIT 9001234568 (DV pegado); ahora se separa y se valida."""
    base = {
        "tipo_persona": "NATURAL",  # JURIDICA exigiria un representante legal: no es lo que se prueba aqui
        "tipo_documento": "NIT",
        "razon_social": "DV PRUEBA SAS",
        "regimen_tributario": "ORDINARIO",
    }
    r = api_admin.post(
        "/api/v1/clientes/", {**base, "numero_documento": "900.123.456-8"}, format="json"
    )
    assert r.status_code == 201, r.content
    c = Cliente.objects.get(uuid=r.json()["uuid"])
    assert (c.numero_documento, c.digito_verificacion) == ("900123456", "8")

    # DV escrito aparte: se acepta si coincide y se rechaza si no.
    ok = api_admin.post(
        "/api/v1/clientes/",
        {
            **base,
            "razon_social": "OTRO SAS",
            "numero_documento": "901123299",
            "digito_verificacion": "1",
        },
        format="json",
    )
    assert ok.status_code == 201, ok.content
    mal = api_admin.post(
        "/api/v1/clientes/",
        {
            **base,
            "razon_social": "MAL SAS",
            "numero_documento": "800197268",
            "digito_verificacion": "9",
        },
        format="json",
    )
    assert mal.status_code in (400, 422) and "digito_verificacion" in str(mal.json())
    # DV distinto al del guion: tambien se rechaza.
    choque = api_admin.post(
        "/api/v1/clientes/",
        {
            **base,
            "razon_social": "CHOQUE SAS",
            "numero_documento": "800197268-4",
            "digito_verificacion": "9",
        },
        format="json",
    )
    assert choque.status_code in (400, 422) and "digito_verificacion" in str(choque.json())
    # Un documento que no es NIT no se toca.
    cc = api_admin.post(
        "/api/v1/clientes/",
        {
            **base,
            "tipo_persona": "NATURAL",
            "tipo_documento": "CC",
            "razon_social": "PERSONA",
            "numero_documento": "123-456",
        },
        format="json",
    )
    assert (
        cc.status_code == 201
        and Cliente.objects.get(uuid=cc.json()["uuid"]).numero_documento == "123456"
    )
