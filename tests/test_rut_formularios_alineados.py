"""Los formularios Nuevo cliente / Nuevo proveedor tienen una casilla por cada dato que sale del RUT."""

from pathlib import Path

import pytest

from apps.proveedores.models import Proveedor
from services.rut_digest.mapeo import sugerencia_cliente, sugerencia_proveedor
from tests.datos_privados import leer_json

POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.fixture
def rut():
    datos = leer_json(POC)
    datos["representantes"][0]["numero_identificacion"] = "12345678"
    return datos


def _html(api, ruta):
    r = api.get(ruta, HTTP_ACCEPT="text/html")
    assert r.status_code == 200
    return r.content.decode()


def test_cada_dato_del_rut_tiene_casilla_en_nuevo_cliente(api_admin, rut):
    html = _html(api_admin, "/api/v1/clientes/render-offcanvas/crear/")
    faltan = [k for k in sugerencia_cliente(rut)["cliente"] if f'id="cliente-{k}"' not in html]
    assert not faltan, f"el formulario de cliente no tiene casilla para: {faltan}"


def test_cada_dato_del_rut_tiene_casilla_en_nuevo_proveedor(api_admin, rut):
    html = _html(api_admin, "/api/v1/proveedores/render-offcanvas/crear/")
    faltan = [
        k for k in sugerencia_proveedor(rut)["proveedor"] if f'id="proveedor-{k}"' not in html
    ]
    assert not faltan, f"el formulario de proveedor no tiene casilla para: {faltan}"


def test_ambos_formularios_comparten_los_campos_comunes(rut):
    comunes = {
        "digito_verificacion",
        "departamento",
        "codigo_postal",
        "telefono_alterno",
        "ciiu_secundario",
    }
    assert comunes <= set(sugerencia_cliente(rut)["cliente"])
    assert comunes <= set(sugerencia_proveedor(rut)["proveedor"])


def test_la_sugerencia_trae_los_valores_del_pdf(rut):
    c = sugerencia_cliente(rut)["cliente"]
    p = sugerencia_proveedor(rut)["proveedor"]
    for d in (c, p):
        assert d["digito_verificacion"] == "1" and d["codigo_postal"] == "057"
        assert d["departamento"] == "Bogota D.C." and d["ciiu_secundario"] == "5820"
        assert d["otras_actividades_ciiu"] == "4321,4330" and d["responsable_iva"] is True
    assert c["ciiu_principal"] == p["actividad_economica_ciiu"] == "8020"


@pytest.mark.django_db
def test_proveedor_desde_rut_guarda_los_campos_nuevos_y_el_formulario_los_corrige(api_admin, rut):
    r = api_admin.post(
        "/api/v1/proveedores/desde-rut/",
        {
            "datos": rut,
            "ajustes": {
                "telefono_alterno": "6015550101",
                "ciiu_secundario": "4321",
                "tipos_suministro": ["MATERIALES"],
            },
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    p = Proveedor.objects.get(uuid=r.json()["uuid"])
    assert (p.codigo_postal, p.ciiu_secundario, p.telefono_alterno) == ("057", "4321", "6015550101")
    assert p.otras_actividades_ciiu == "4321,4330"
    detalle = api_admin.get(f"/api/v1/proveedores/{p.uuid}/").json()
    assert detalle["codigo_postal"] == "057" and detalle["otras_actividades_ciiu"] == "4321,4330"
    parcial = api_admin.patch(
        f"/api/v1/proveedores/{p.uuid}/", {"codigo_postal": "110111"}, format="json"
    )
    assert parcial.status_code == 200
    p.refresh_from_db()
    assert (
        p.codigo_postal == "110111" and p.ciiu_secundario == "4321"
    )  # un PATCH no reinicia lo demas


@pytest.mark.django_db
def test_proveedor_valida_ciiu_y_codigo_postal(api_admin):
    cuerpo = {
        "tipo_persona": "NATURAL",
        "tipo_documento": "CC",
        "numero_documento": "7001",
        "razon_social": "PRV VALIDA",
        "regimen_tributario": "ORDINARIO",
        "ciiu_secundario": "12",
        "codigo_postal": "xx",
    }
    r = api_admin.post("/api/v1/proveedores/", cuerpo, format="json")
    assert r.status_code in (400, 422)
    texto = str(r.json())
    assert "ciiu_secundario" in texto and "codigo_postal" in texto


def test_cada_dato_del_rut_tiene_casilla_en_la_empresa(api_admin, rut):
    from services.rut_digest.mapeo import sugerencia_empresa

    r = api_admin.get(
        "/api/v1/empresas/gestor-offcanvas/", HTTP_ACCEPT="*/*"
    )  # solo renderiza JSON: se pide */* como HTMX
    assert r.status_code == 200
    html = r.content.decode()
    faltan = [k for k in sugerencia_empresa(rut)["empresa"] if f'id="empresa-{k}"' not in html]
    assert not faltan, f"el formulario de la empresa no tiene casilla para: {faltan}"
    for ident in (
        "rut-archivo",
        "btn-leer-rut",
        "rut-revision",
        "empresa-sync",
        "empresa-sync-pasos",
    ):
        assert f'id="{ident}"' in html, ident


@pytest.mark.django_db
def test_proveedor_separa_el_dv_del_nit_y_lo_valida(api_admin):
    """Auditoria proveedores #1: `900123456-8` guardaba el NIT 9001234568 (DV pegado); ahora se separa y se valida."""
    from apps.proveedores.models import Proveedor

    base = {
        "tipo_persona": "NATURAL",
        "tipo_documento": "NIT",
        "razon_social": "PRV DV",
        "regimen_tributario": "ORDINARIO",
        "tipos_suministro": ["MATERIALES"],
    }
    r = api_admin.post(
        "/api/v1/proveedores/", {**base, "numero_documento": "900.123.456-8"}, format="json"
    )
    assert r.status_code == 201, r.content
    p = Proveedor.objects.get(uuid=r.json()["uuid"])
    assert (p.numero_documento, p.digito_verificacion) == ("900123456", "8")
    mal = api_admin.post(
        "/api/v1/proveedores/",
        {
            **base,
            "razon_social": "PRV MAL",
            "numero_documento": "800197268",
            "digito_verificacion": "9",
        },
        format="json",
    )
    assert mal.status_code in (400, 422) and "digito_verificacion" in str(mal.json())
    choque = api_admin.post(
        "/api/v1/proveedores/",
        {
            **base,
            "razon_social": "PRV CHOQUE",
            "numero_documento": "800197268-4",
            "digito_verificacion": "9",
        },
        format="json",
    )
    assert choque.status_code in (400, 422) and "digito_verificacion" in str(choque.json())
    ok = api_admin.patch(
        f"/api/v1/proveedores/{p.uuid}/", {"telefono_contacto": "6011111111"}, format="json"
    )
    assert ok.status_code == 200  # un PATCH que no toca el documento no revalida el DV
