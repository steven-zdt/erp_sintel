"""Pruebas del servicio RUT Digest (libreria pura, sin BD)."""

import copy
import csv
import io
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from services.rut_digest import a_cliente, calcular_dv, dv_coincide, serializar, validar
from services.rut_digest.contracts import OcrNoDisponibleError
from services.rut_digest.ocr import TesseractOcr
from services.rut_digest.validators import ciiu_valido, correo_valido
from tests.datos_privados import leer_json

POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.fixture
def rut():
    return leer_json(POC)


@pytest.mark.parametrize(
    ("nit", "dv"),
    [("901123299", 1), ("890304099", 3), ("860067378", 7)],  # Sintel, Hoteles Estelar, JM Security
)
def test_dv_de_nits_reales(nit, dv):
    assert calcular_dv(nit) == dv
    assert dv_coincide(nit, dv)
    assert not dv_coincide(nit, (dv + 1) % 10)


def test_dv_rechaza_nit_invalido():
    with pytest.raises(ValueError, match="NIT invalido"):
        calcular_dv("90112A299")
    assert not dv_coincide("abc", 1)
    assert not dv_coincide("901123299", None)


def test_catalogos_basicos():
    assert ciiu_valido("8020") and ciiu_valido("4321")
    assert not ciiu_valido("802") and not ciiu_valido("0020") and not ciiu_valido(None)
    assert correo_valido("facturacionsintelsas@gmail.com")
    assert not correo_valido("sin-arroba") and not correo_valido("")


def test_resultado_de_la_poc_es_valido(rut):
    assert validar(rut) == []


def test_validar_detecta_problemas(rut):
    malo = copy.deepcopy(rut)
    malo["identificacion"]["dv"] = 5
    malo["ubicacion"]["correo_electronico"] = "no-es-correo"
    malo["actividades_economicas"]["principal"]["ciiu"] = "80"
    malo["responsabilidades"].append({"codigo": "7"})
    errores = validar(malo)
    assert "el DV no coincide con el NIT" in errores
    assert any("correo_electronico" in e for e in errores)
    assert any("principal.ciiu" in e for e in errores)
    assert any("codigo invalido" in e for e in errores)
    assert "falta el bloque origen" in validar({"esquema_version": "1.0"})


def test_serializar_json_csv_xml(rut):
    contenido, tipo = serializar(rut, "json")
    assert (
        tipo == "application/json" and json.loads(contenido)["identificacion"]["nit"] == "901123299"
    )

    contenido, tipo = serializar(rut, "csv")
    filas = dict(list(csv.reader(io.StringIO(contenido)))[1:])
    assert tipo == "text/csv"
    assert filas["identificacion.razon_social"] == "SINTEL TECNOLOGY SAS"
    assert filas["responsabilidades.5.codigo"] == "48"

    contenido, tipo = serializar(rut, "xml")
    raiz = ET.fromstring(contenido)
    assert tipo == "application/xml"
    assert raiz.findtext("identificacion/nit") == "901123299"
    assert raiz.findtext("origen/documento_en_tramite") == "true"

    with pytest.raises(ValueError, match="formato no soportado"):
        serializar(rut, "pdf")


def test_mapeo_a_cliente(rut):
    c = a_cliente(rut)
    assert c["numero_documento"] == "901123299-1"
    assert c["tipo_persona"] == "JURIDICA" and c["tipo_documento"] == "NIT"
    assert c["regimen_tributario"] == "SIMPLE"  # responsabilidad 47
    assert c["es_retenedor"] is True  # responsabilidades 07/09
    assert c["email"] == "facturacionsintelsas@gmail.com" and c["ciudad"] == "Bogota, D.C."


def test_mapeo_regimen_sin_simple(rut):
    sin_simple = copy.deepcopy(rut)
    sin_simple["responsabilidades"] = [{"codigo": "48"}]
    assert a_cliente(sin_simple)["regimen_tributario"] == "ORDINARIO"
    assert a_cliente(sin_simple)["es_retenedor"] is False
    sin_iva = copy.deepcopy(rut)
    sin_iva["responsabilidades"] = []
    assert a_cliente(sin_iva)["regimen_tributario"] == "NO_RESP"


def test_ocr_no_disponible_da_error_controlado(tmp_path):
    motor = TesseractOcr(ejecutable=str(tmp_path / "no_existe.exe"))
    assert motor.disponible() is False
    with pytest.raises(OcrNoDisponibleError) as exc:
        motor.reconocer(b"png")
    assert exc.value.http_status == 503 and exc.value.codigo == "ocr_no_disponible"
