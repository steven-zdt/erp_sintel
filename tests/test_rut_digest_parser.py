"""Pruebas del parser por zonas del RUT con la salida real del OCR (fixture sin dependencias de OCR)."""

import os
from pathlib import Path

import pytest

from services.rut_digest.contracts import (
    EstadoDigest,
    NoEsRutError,
    OcrNoDisponibleError,
    PdfInvalidoError,
)
from services.rut_digest.parser_ocr import (
    Frag,
    espaciar,
    fecha_desde_digitos,
    interpretar,
    limpiar_digitos,
    normalizar_lugar,
)
from services.rut_digest.servicio import validar_pdf
from tests.datos_privados import leer_json

FIXTURE = Path(__file__).parent / "fixtures" / "rut_sintel_ocr_pasada1.json"


def _letras(texto, conf=0.99):
    return [{"c": c, "conf": conf, "x0": i * 12, "x1": i * 12 + 11} for i, c in enumerate(texto)]


# Lecturas de zona reales (segunda pasada); la cedula del fixture es sintetica (12345678).
ZONAS = {
    "nit": _letras("9011232991", 0.87),
    "seccional": _letras("32"),
    "act_principal_fecha": _letras("20180601"),
    "act_secundaria_fecha": _letras(
        "2024113"
    ),  # lectura real incompleta: debe reparar con la pasada 1
    "otras": _letras("43214330"),
    "rep0_fecha": [
        {"c": t, "conf": 0.8, "x0": i, "x1": i}
        for i, t in enumerate(["L2", "n", "2", "5", "n", "6", "1", "1"])
    ],
    "rep0_id": _letras("12345678"),
}


@pytest.fixture(scope="module")
def paginas():
    return leer_json(FIXTURE)["paginas"]


def test_interpretar_con_segunda_pasada(paginas):
    pedidas = []

    def leer_zonas(zonas):
        pedidas.extend(z["id"] for z in zonas)
        return {z["id"]: ZONAS[z["id"]] for z in zonas if z["id"] in ZONAS}

    r = interpretar(paginas, leer_zonas)
    d = r.datos
    ident, ubic, act = d["identificacion"], d["ubicacion"], d["actividades_economicas"]
    assert set(ZONAS) <= set(pedidas)
    assert (ident["nit"], ident["dv"]) == ("901123299", 1)
    assert ident["razon_social"] == "SINTEL TECNOLOGY SAS"
    assert ident["tipo_contribuyente"] == "PERSONA_JURIDICA"
    assert ident["direccion_seccional"] == {"codigo": "32", "nombre": "Impuestos de Bogota"}
    assert ubic["direccion_principal"] == "CL 30 A SUR 68 D 20"
    assert ubic["correo_electronico"] == "facturacionsintelsas@gmail.com"
    assert (ubic["pais"]["codigo"], ubic["pais"]["nombre"]) == ("169", "COLOMBIA")
    assert ubic["ciudad"] == "Bogota, D.C." and ubic["codigo_municipio"] == "001"
    assert ubic["telefono_1"] == "3196561797" and ubic["codigo_postal"] == "057"
    assert act["principal"] == {"ciiu": "8020", "fecha_inicio": "2018-06-01"}
    assert act["secundaria"] == {
        "ciiu": "5820",
        "fecha_inicio": "2024-11-13",
    }  # reparada desde la pasada 1
    assert act["otras"] == [{"ciiu": "4321"}, {"ciiu": "4330"}]
    assert [x["codigo"] for x in d["responsabilidades"]] == [
        "07",
        "09",
        "14",
        "42",
        "47",
        "48",
        "52",
        "55",
    ]
    rep = d["representantes"][0]
    assert rep["representacion"]["codigo"] == "18" and rep["fecha_inicio"] == "2025-06-11"
    assert (rep["primer_apellido"], rep["segundo_apellido"]) == ("DOMINGUEZ", "TORRES")
    assert (rep["primer_nombre"], rep["otros_nombres"]) == ("CHRISTIAN", "STEVEN")
    assert rep["numero_identificacion"] == "12345678" and rep["tipo_documento"]["codigo"] == "13"
    o = d["origen"]
    assert o["numero_formulario"] == "141227591469" and o["concepto"] == "ACTUALIZACION"
    assert o["fecha_generacion_pdf"] == "2026-01-05T11:29:32"
    assert r.errores == []
    # el RUT esta "en tramite" (marca de agua): nunca se da por OK sin revision
    assert r.estado == EstadoDigest.REQUIERE_REVISION and o["documento_en_tramite"] is True


def test_interpretar_sin_segunda_pasada_calcula_dv_y_avisa(paginas):
    r = interpretar(paginas, None)
    assert r.datos["identificacion"]["nit"] == "901123299" and r.datos["identificacion"]["dv"] == 1
    assert any("dv" in a for a in r.advertencias)
    assert r.datos["validaciones"]["dv_nit_coincide"] is False  # el DV no se leyo del documento
    assert r.datos["actividades_economicas"]["secundaria"]["fecha_inicio"] == "2024-11-13"
    assert (
        r.datos["representantes"][0]["fecha_inicio"] is None
    )  # '2025061': 7 digitos, no reparable
    assert any("fecha_inicio" in a for a in r.advertencias)


def test_no_es_rut():
    pagina = {
        "numero": 1,
        "ancho": 2550,
        "alto": 3301,
        "fragmentos": [
            {"texto": "Factura de venta", "conf": 0.99, "caja": [10, 10, 300, 40], "chars": []}
        ],
    }
    with pytest.raises(NoEsRutError) as exc:
        interpretar([pagina])
    assert exc.value.http_status == 422


def test_fecha_desde_digitos():
    assert fecha_desde_digitos("20180601") == ("2018-06-01", False)
    assert fecha_desde_digitos("20241413") == (
        "2024-11-13",
        True,
    )  # 4 -> 1, unica correccion valida
    assert fecha_desde_digitos("2025061") == (None, False)
    assert fecha_desde_digitos("99999999") == (None, False)


def test_limpiar_digitos_y_lugares():
    assert limpiar_digitos("L2n25n611") == "20250611"  # n -> 0, se descarta la 'L' suelta
    assert (
        normalizar_lugar("Bogota,D.C.") == "Bogota, D.C."
        and normalizar_lugar("BogotaD.C.") == "Bogota D.C."
    )
    assert normalizar_lugar(None) is None


def test_espaciar_usa_huecos_entre_caracteres():
    chars = [
        {"c": c, "x0": x0, "x1": x0 + 10}
        for c, x0 in [("A", 0), ("B", 10), ("C", 20), ("D", 40), ("E", 50)]
    ]
    f = Frag("ABCDE", 1.0, 0, 0, 60, 10, chars)
    assert espaciar(f) == "ABC DE" and espaciar(f, None) == "ABCDE"
    assert espaciar(Frag("A B", 1.0, 0, 0, 10, 10, chars)) == "A B"  # ya trae espacios


def test_validar_pdf():
    with pytest.raises(PdfInvalidoError) as exc:
        validar_pdf(b"no es pdf")
    assert exc.value.http_status == 400
    with pytest.raises(PdfInvalidoError, match="maximo"):
        validar_pdf(b"%PDF-" + b"0" * (10 * 1024 * 1024))
    validar_pdf(b"%PDF-1.7\n...")


@pytest.mark.skipif(
    not os.environ.get("RUT_PDF_PRUEBA"),
    reason="define RUT_PDF_PRUEBA con la ruta de un RUT en PDF",
)
def test_extremo_a_extremo_con_ocr_real():
    from services.rut_digest.motor_rapidocr import MotorRapidOcr
    from services.rut_digest.servicio import digest_ruta

    if not MotorRapidOcr().disponible():
        pytest.skip("no existe .venv-ocr")
    try:
        r = digest_ruta(Path(os.environ["RUT_PDF_PRUEBA"]))
    except OcrNoDisponibleError as exc:
        pytest.skip(str(exc))
    assert r.datos["identificacion"]["nit"] == "901123299" and r.datos["identificacion"]["dv"] == 1
