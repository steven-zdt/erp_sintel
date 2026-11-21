"""Ventas > Notas credito: cargar, vincular a su factura de venta, pendientes y listado (2026-11-21).

El parseo del XML se simula con un DTO igual al del pipeline real (NC137 de la BD real); la persistencia es la
real de Facturas (`guardar_desde_dto`).
"""

import io
import zipfile
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.empresa.models import Sede
from apps.facturas.models import Factura, NotaCredito
from apps.facturas.services.business_service import FacturaBusinessService
from apps.ventas.models import CargaNotaCredito
from apps.ventas.services.notas_credito_service import NotasCreditoVentaService

URL = "/api/v1/ventas/notas-credito/"
CUFE_FV = "CUFE-FV-360-" + "A" * 40
CUDE_NC = "CUDE-NC-137-" + "B" * 40


@pytest.fixture
def sede(db):
    return Sede.objects.create(nombre="Principal")


def _dto(empresa, emisor=None, ref_numero="FST360", ref_cufe=CUFE_FV, cude=CUDE_NC, numero="NC137"):
    return {
        "document_type": "creditnote.ubl21",
        "type": "creditnote",
        "numero": numero,
        "identificadores": {"cude": cude, "cufe": cude, "numero": numero},
        "fecha_emision": "2026-03-20T10:12:00-05:00",
        "emisor": {"nit": emisor or empresa.nit, "razon_social": "SINTEL"},
        "receptor": {"nit": "901167267", "razon_social": "JM TRACKING"},
        "totales": {
            "moneda": "COP",
            "subtotal": "424401.00",
            "impuestos": "80636.19",
            "total": "505037.19",
            "reteiva": "0.00",
            "retefuente": "0.00",
            "reteica": "0.00",
        },
        "referencia": {"numero": ref_numero, "cufe": ref_cufe, "tipo": "invoice"},
        "motivo": "Anulacion de factura electronica",
        "formato_origen": "xml",
    }


@pytest.fixture
def parser(monkeypatch, empresa):
    """El contenido del archivo elige el DTO: b'<ajena/>' -> emisor ajeno, b'<factura/>' -> no es nota."""

    def falso(contenido, filename="x.xml", preview=False, **kw):
        assert preview, "el servicio solo debe usar el pipeline para LEER"
        if b"ajena" in contenido:
            return {"dto": _dto(empresa, emisor="800999111")}, 200
        if b"factura" in contenido:
            d = _dto(empresa)
            d["type"], d["document_type"] = "invoice", "invoice.ubl21"
            return {"dto": d}, 200
        if b"otra" in contenido:
            return {"dto": _dto(empresa, cude="CUDE-OTRA-" + "C" * 40, numero="NC999")}, 200
        if b"rota" in contenido:
            return {"error": "parse_error", "message": "XML mal formado"}, 422
        return {"dto": _dto(empresa)}, 200

    monkeypatch.setattr(FacturaBusinessService, "importar_documento", staticmethod(falso))


def _factura_venta(empresa, sede):
    return Factura.objects.create(
        sede=sede,
        numero="FST360",
        prefijo="FST",
        consecutivo=360,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision="2026-03-06T10:00:00Z",
        emisor_nit=empresa.nit,
        emisor_razon_social="SINTEL",
        receptor_nit="901167267",
        receptor_razon_social="JM TRACKING",
        subtotal=Decimal("424401.00"),
        impuestos=Decimal("80636.19"),
        total=Decimal("505037.19"),
        cufe=CUFE_FV,
    )


@pytest.mark.django_db
def test_nota_sin_su_factura_queda_pendiente_y_se_vincula_al_sincronizar(parser, empresa, sede):
    [c] = NotasCreditoVentaService.cargar([("nc137.xml", b"<nc/>")])
    assert c.estado == CargaNotaCredito.Estado.PENDIENTE_FACTURA
    assert c.ref_factura_numero == "FST360" and c.total == Decimal("505037.19")
    assert not NotaCredito.objects.exists()  # sin certeza no se crea nada
    lista = NotasCreditoVentaService.listado()
    assert lista["kpis"]["pendientes_factura"] == 1 and lista["kpis"]["notas"] == 0

    factura = _factura_venta(empresa, sede)
    assert NotasCreditoVentaService.sincronizar() == {"revisadas": 1, "vinculadas": 1}
    c.refresh_from_db()
    nota = NotaCredito.objects.get(numero="NC137")
    assert c.estado == CargaNotaCredito.Estado.VINCULADA and c.nota_credito == nota
    assert nota.factura == factura

    lista = NotasCreditoVentaService.listado()
    assert lista["kpis"]["notas"] == 1 and lista["kpis"]["pendientes_factura"] == 0
    fila = next(f for f in lista["filas"] if f["numero"] == "NC137")
    assert fila["factura"]["numero"] == "FST360" and fila["factura"]["anulada_por_completo"]
    assert fila["origen"] == "VENTAS"


@pytest.mark.django_db
def test_mismo_archivo_dos_veces_no_duplica(parser, empresa, sede):
    _factura_venta(empresa, sede)
    NotasCreditoVentaService.cargar([("nc137.xml", b"<nc/>")])
    [c] = NotasCreditoVentaService.cargar([("nc137.xml", b"<nc/>")])
    assert c.estado == CargaNotaCredito.Estado.VINCULADA
    assert CargaNotaCredito.objects.count() == 1 and NotaCredito.objects.count() == 1


@pytest.mark.django_db
def test_rechazos_ajena_no_es_nota_ilegible_y_conflicto(parser, empresa, sede):
    _factura_venta(empresa, sede)
    NotasCreditoVentaService.cargar([("nc137.xml", b"<nc/>")])  # la factura ya queda con su nota
    cargas = NotasCreditoVentaService.cargar(
        [
            ("a.xml", b"<ajena/>"),
            ("b.xml", b"<factura/>"),
            ("c.xml", b"<rota/>"),
            ("d.xml", b"<otra/>"),  # otra nota contra la misma factura
        ]
    )
    E = CargaNotaCredito.Estado
    assert [c.estado for c in cargas] == [E.AJENA, E.NO_ES_NOTA, E.ERROR, E.CONFLICTO]
    assert "ya tiene la nota credito NC137" in cargas[3].mensaje
    assert NotasCreditoVentaService.listado()["kpis"]["con_problema"] == 4


@pytest.mark.django_db
def test_api_carga_zip_y_permisos(parser, api_operador, api_visor, empresa, sede):
    _factura_venta(empresa, sede)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("NC137.xml", "<nc/>")
        z.writestr("NC137.pdf", "%PDF")  # el PDF del ZIP se ignora
    zip_file = SimpleUploadedFile("NC137.zip", buf.getvalue(), content_type="application/zip")

    assert api_visor.get(URL).status_code == 200
    assert (
        api_visor.post(URL + "cargar/", {"archivos": [zip_file]}, format="multipart").status_code
        == 403
    )

    zip_file.seek(0)
    r = api_operador.post(URL + "cargar/", {"archivos": [zip_file]}, format="multipart")
    assert r.status_code == 200, r.content
    assert r.json()["resumen"] == {"VINCULADA": 1}
    cuerpo = api_operador.get(URL).json()
    assert cuerpo["kpis"]["notas"] == 1
    assert cuerpo["filas"][0]["factura"]["numero"] == "FST360"
    assert api_operador.get(URL + "?buscar=FST360").json()["kpis"]["notas"] == 1

    otro = SimpleUploadedFile("x.txt", b"hola", content_type="text/plain")
    assert api_operador.post(
        URL + "cargar/", {"archivos": [otro]}, format="multipart"
    ).status_code in (400, 422)
