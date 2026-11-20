"""Declaraciones DIAN (F-2593 del Simple): lectura del PDF, carga, contraste con el ERP y estado en Obligaciones."""

import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from reportlab.pdfgen import canvas

from apps.empresa.models import DeclaracionDian, Sede
from apps.empresa.services.declaracion_service import DeclaracionDianService, rango_bimestre
from apps.empresa.services.liquidacion_dian import liquidacion_periodo
from apps.empresa.services.obligaciones_dian import obligaciones_dian
from apps.facturas.models import Factura
from services.declaraciones_dian import FormularioNoSoportadoError, PdfInvalidoError, leer_f2593

URL = "/api/v1/empresas/declaraciones-dian/"
CARPETA = Path(__file__).resolve().parents[3] / "For_simple"
P1 = CARPETA / "25936606257037.pdf"
P4 = CARPETA / "25936609985632.pdf"
requiere_pdf = pytest.mark.skipif(
    not P1.exists(), reason="PDF de ejemplo (For_simple) no disponible"
)


@pytest.fixture
def sintel(empresa):
    empresa.nit, empresa.dv = "901123299", "1"
    empresa.ciiu_principal = "8020"
    empresa.save()
    return empresa


def _subir(api, ruta=P1):
    archivo = SimpleUploadedFile(ruta.name, ruta.read_bytes(), content_type="application/pdf")
    return api.post(URL, {"archivo": archivo}, format="multipart")


# ------------------------------------------------------------------ lector
@requiere_pdf
def test_lee_el_bimestre_1_de_2025():
    r = leer_f2593(P1.read_bytes())
    v = r["valores"]
    assert (r["formulario"], r["anio"], r["periodo"], r["nit"]) == ("F-2593", 2025, 1, "901123299")
    assert r["numero_formulario"] == "25936606257037"
    assert (r["recibo_490"], r["fecha_pago"], r["tarifa"]) == ("4910937619340", "2025-05-30", "1.6")
    assert v["ingresos_brutos"] == "37724000.00"
    assert v["ingresos_no_constitutivos"] == "10100000.00"
    assert v["ingresos_netos"] == "27624000.00"
    assert v["anticipo_simple"] == "442000.00"
    assert v["anticipo_componente_ica"] == "331000.00"
    assert v["iva_generado"] == "5248000.00"
    assert v["iva_descontable"] == "5800000.00"
    assert v["excedente_iva"] == "552000.00"
    ica = r["ica"]
    assert (ica["municipio_codigo"], ica["ciiu"], ica["tarifa_por_mil"]) == ("11001", "8020", "12")
    # Hoja 2 (desde 2026-11-18): base del ICA y valores a pagar 77-79.
    assert (
        ica["ingresos_brutos_municipio"],
        ica["excluidos_no_gravados"],
        ica["ingresos_gravables"],
    ) == (
        "37724000.00",
        "10100000.00",
        "27624000.00",
    )
    assert ica["componente_ica"] == ica["saldo_a_pagar_ica"] == "331000.00"
    assert (v["valor_a_pagar_anticipo"], v["valor_a_pagar_iva"]) == ("0.00", "0.00")
    assert r["filas_sin_nombre"] == {} and r["advertencias"] == []


@requiere_pdf
def test_lee_un_bimestre_con_iva_a_pagar():
    r = leer_f2593(P4.read_bytes())
    assert r["periodo"] == 4
    assert r["valores"]["total_pagar_iva"] == "814000.00"
    assert r["valores"]["reteiva_practicada_a_la_empresa"] == "986000.00"
    assert r["advertencias"] == []


def test_rechaza_lo_que_no_es_un_2593():
    with pytest.raises(PdfInvalidoError):
        leer_f2593(b"no es un pdf")
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 700, "Documento cualquiera " * 20)
    c.save()
    with pytest.raises(FormularioNoSoportadoError):
        leer_f2593(buf.getvalue())


def test_rango_bimestre():
    assert rango_bimestre(2026, 1) == (date(2026, 1, 1), date(2026, 2, 28))
    assert rango_bimestre(2024, 1) == (date(2024, 1, 1), date(2024, 2, 29))
    assert rango_bimestre(2026, 6) == (date(2026, 11, 1), date(2026, 12, 31))


# ------------------------------------------------------------------ API
@requiere_pdf
@pytest.mark.django_db
class TestApi:
    def test_carga_idempotente_y_roles(self, api_admin, api_operador, api_visor, sintel):
        r = _subir(api_admin)
        assert r.status_code == 201, r.content
        cuerpo = r.json()
        assert cuerpo["creada"] is True
        assert cuerpo["anio"] == 2025 and cuerpo["periodo"] == 1
        assert cuerpo["valores"]["anticipo_simple"] == "442000.00"
        assert cuerpo["vigente"] is True

        otra = _subir(api_admin)
        assert otra.status_code == 200 and otra.json()["creada"] is False
        assert DeclaracionDian.objects.count() == 1

        assert _subir(api_operador).status_code == 403
        assert _subir(api_visor).status_code == 403
        assert api_operador.get(URL).status_code == 200
        assert api_visor.get(URL).status_code == 403
        assert api_operador.get(URL, {"anio": 2025}).json()["count"] == 1
        assert api_operador.get(URL, {"anio": 2024}).json()["count"] == 0

    def test_formulario_de_otro_nit_se_rechaza(self, api_admin, empresa):
        empresa.nit, empresa.dv = "800000001", "1"
        empresa.save()
        r = _subir(api_admin)
        assert r.status_code in (400, 422)
        assert DeclaracionDian.objects.count() == 0

    def test_no_pdf_y_no_2593(self, api_admin, sintel):
        archivo = SimpleUploadedFile("x.pdf", b"nada", content_type="application/pdf")
        r = api_admin.post(URL, {"archivo": archivo}, format="multipart")
        assert r.status_code == 400
        assert r.json()["codigo"] == "pdf_invalido"

    def test_descarga_resumen_y_contraste_sin_facturas(self, api_admin, api_operador, sintel):
        uuid = _subir(api_admin).json()["uuid"]
        pdf = api_operador.get(f"{URL}{uuid}/descargar/")
        assert pdf.status_code == 200 and b"".join(pdf.streaming_content).startswith(b"%PDF")

        resumen = api_operador.get(URL + "resumen/", {"anio": 2025}).json()
        assert [b["declaracion"] is not None for b in resumen["bimestres"]] == [
            True,
            False,
            False,
            False,
            False,
            False,
        ]
        assert api_operador.get(URL + "resumen/", {"anio": "abc"}).status_code == 400

        c = api_operador.get(f"{URL}{uuid}/contraste/").json()
        assert c["facturas_erp"] == 0
        assert any("no tiene facturas" in a for a in c["avisos"])
        ingresos = next(x for x in c["lineas"] if x["concepto"].startswith("Ingresos"))
        assert ingresos["declarado"] == "37724000.00" and ingresos["erp"] == "0.00"
        assert ingresos["coincide"] is False

    def test_contraste_con_facturas_que_coinciden(self, api_admin, sintel):
        sede = Sede.objects.create(nombre="Sede contraste")
        Factura.objects.create(
            sede=sede,
            numero="DC-1",
            prefijo="DC",
            consecutivo=1,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza="VENTA",
            fecha_emision="2025-01-20T10:00:00Z",
            emisor_nit="901123299",
            emisor_razon_social="SINTEL",
            receptor_nit="900111222",
            receptor_razon_social="CLIENTE",
            subtotal=Decimal("37724000"),
            impuestos=Decimal("5248000"),
            total=Decimal("42972000"),
            cufe="CUFE-DC-1-" + "X" * 20,
        )
        d, _ = DeclaracionDianService.registrar(P1.read_bytes(), P1.name, None)
        c = DeclaracionDianService.contraste(d)
        por_concepto = {x["concepto"]: x for x in c["lineas"]}
        assert por_concepto["Ingresos brutos (ventas)"]["coincide"] is True
        assert por_concepto["IVA generado"]["coincide"] is True
        assert por_concepto["IVA descontable (compras)"]["coincide"] is False


# ------------------------------------------------------------------ alineacion con el resto del modulo
@requiere_pdf
@pytest.mark.django_db
def test_la_liquidacion_cita_la_ultima_tarifa_declarada(sintel):
    assert (
        liquidacion_periodo(date(2026, 1, 1), date(2026, 2, 28))["simple"][
            "ultima_tarifa_declarada"
        ]
        is None
    )
    DeclaracionDianService.registrar(P4.read_bytes(), P4.name, None)
    r = liquidacion_periodo(date(2026, 1, 1), date(2026, 2, 28))
    assert r["simple"]["ultima_tarifa_declarada"] == {
        "tarifa": Decimal("2.00"),
        "anio": 2025,
        "periodo": 4,
    }
    assert r["simple"]["anticipo"] is None  # la tarifa de referencia NO se aplica sola
    assert any("ultima declarada fue 2.00 %" in a for a in r["avisos"])


@requiere_pdf
@pytest.mark.django_db
def test_obligaciones_marca_el_bimestre_presentado(sintel):
    sintel.responsabilidades_rut = "47"
    sintel.save()
    DeclaracionDianService.registrar(P1.read_bytes(), P1.name, None)
    en_mayo = obligaciones_dian(sintel, hoy=date(2025, 5, 10))  # ultimo bimestre terminado: 2025-B2
    assert (
        next(o for o in en_mayo["obligaciones"] if o["formulario"] == "F-2593")["presentada"]
        is None
    )
    en_marzo = obligaciones_dian(sintel, hoy=date(2025, 3, 5))  # ultimo terminado: 2025-B1
    assert (
        next(o for o in en_marzo["obligaciones"] if o["formulario"] == "F-2593")["presentada"][
            "numero_formulario"
        ]
        == "25936606257037"
    )
