"""Ventas > Notas credito: cargar, vincular a su factura de venta, pendientes y listado (2026-11-21).

El parseo del XML se simula con un DTO igual al del pipeline real (NC137 de la BD real); la persistencia es la
real de Facturas (`guardar_desde_dto`).
"""

import io
import zipfile
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import ValidationError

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
        if b"<CreditNote" in contenido:  # como el pipeline real ante una nota sin BillingReference
            return {
                "error": "validation_failed",
                "message": "Referencia debe incluir numero o CUFE",
            }, 422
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
    assert lista["kpis"]["pendientes"] == 1 and lista["kpis"]["vinculadas"] == 0

    factura = _factura_venta(empresa, sede)
    assert NotasCreditoVentaService.sincronizar() == {"revisadas": 1, "vinculadas": 1}
    c.refresh_from_db()
    nota = NotaCredito.objects.get(numero="NC137")
    assert c.estado == CargaNotaCredito.Estado.VINCULADA and c.nota_credito == nota
    assert nota.factura == factura

    lista = NotasCreditoVentaService.listado()
    assert lista["kpis"]["vinculadas"] == 1 and lista["kpis"]["pendientes"] == 0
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


NC_SIN_REFERENCIA = """<?xml version="1.0" encoding="utf-8"?>
<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
 <cbc:CustomizationID>22</cbc:CustomizationID>
 <cbc:ID>NC138</cbc:ID>
 <cbc:UUID>CUDE-NC-138-{cola}</cbc:UUID>
 <cbc:IssueDate>2026-03-24</cbc:IssueDate>
 <cbc:IssueTime>13:11:00-05:00</cbc:IssueTime>
 <cbc:Note>Nota credito a factura 316 ya que se devuelve el dinero al cliente</cbc:Note>
 <cac:DiscrepancyResponse><cbc:ReferenceID></cbc:ReferenceID><cbc:ResponseCode>4</cbc:ResponseCode></cac:DiscrepancyResponse>
 <cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID></cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>
 <cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme><cbc:RegistrationName>SINTEL</cbc:RegistrationName>
  <cbc:CompanyID>{nit}</cbc:CompanyID></cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>
 <cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme><cbc:RegistrationName>ANTARES LTDA</cbc:RegistrationName>
  <cbc:CompanyID>830034499</cbc:CompanyID></cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>
 <cac:TaxTotal><cbc:TaxAmount currencyID="COP">2019699.24</cbc:TaxAmount></cac:TaxTotal>
 <cac:LegalMonetaryTotal><cbc:LineExtensionAmount currencyID="COP">10629996.00</cbc:LineExtensionAmount>
  <cbc:PayableAmount currencyID="COP">12649695.24</cbc:PayableAmount></cac:LegalMonetaryTotal>
</CreditNote>"""


def _factura_316(empresa, sede):
    return Factura.objects.create(
        sede=sede,
        numero="FST316",
        prefijo="FST",
        consecutivo=316,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision="2025-11-10T10:00:00Z",
        emisor_nit=empresa.nit,
        emisor_razon_social="SINTEL",
        receptor_nit="830034499",
        receptor_razon_social="ANTARES LTDA",
        subtotal=Decimal("10629996.00"),
        impuestos=Decimal("2019699.24"),
        total=Decimal("12649695.24"),
        cufe="CUFE-FV-316-" + "D" * 40,
    )


@pytest.mark.django_db
def test_nota_sin_referencia_se_lista_y_un_admin_la_asocia(parser, empresa, sede):
    xml = NC_SIN_REFERENCIA.format(nit=empresa.nit, cola="E" * 40).encode()
    [c] = NotasCreditoVentaService.cargar([("NC-1-38.xml", xml)])
    E = CargaNotaCredito.Estado
    assert c.estado == E.SIN_REFERENCIA
    assert c.numero == "NC138" and c.total == Decimal("12649695.24") and "factura 316" in c.motivo
    assert "tipo DIAN 22" in c.mensaje
    fila = next(f for f in NotasCreditoVentaService.listado()["filas"] if f["numero"] == "NC138")
    assert fila["puede_asociar"] and fila["tercero"] == "ANTARES LTDA"

    with pytest.raises(ValidationError):
        NotasCreditoVentaService.asociar(c, "FST316", "corto")  # el motivo es obligatorio

    # asociada a una factura que aun no esta en el ERP: queda pendiente, con la referencia manual
    c = NotasCreditoVentaService.asociar(
        c, "fst316", "La nota dice: nota credito a factura 316 (Siigo)."
    )
    assert c.estado == E.PENDIENTE_FACTURA and c.ref_manual and c.ref_factura_numero == "FST316"

    factura = _factura_316(empresa, sede)
    assert NotasCreditoVentaService.sincronizar()["vinculadas"] == 1
    c.refresh_from_db()
    assert c.estado == E.VINCULADA
    nota = NotaCredito.objects.get(numero="NC138")
    assert nota.factura == factura and nota.total == Decimal("12649695.24")


@pytest.mark.django_db
def test_reporte_dian_lista_las_notas_sin_xml_y_el_xml_las_reemplaza(parser, empresa, sede):
    import openpyxl

    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.append(
        [
            "Tipo de documento",
            "CUFE/CUDE",
            "Folio",
            "Prefijo",
            "Fecha Emisión",
            "NIT Emisor",
            "Nombre Emisor",
            "NIT Receptor",
            "Nombre Receptor",
            "IVA",
            "Total",
        ]
    )
    hoja.append(
        [
            "Nota de crédito electrónica",
            CUDE_NC,
            "137",
            "NC",
            "20-03-2026",
            empresa.nit,
            "SINTEL",
            "901167267",
            "JM TRACKING",
            80636.19,
            505037.19,
        ]
    )
    hoja.append(
        [
            "Nota de crédito electrónica",
            "CUDE-PROV-" + "F" * 40,
            "6437",
            "4NEP",
            "21-01-2026",
            "901349813",
            "M SIERRA",
            empresa.nit,
            "SINTEL",
            9166,
            57410,
        ]
    )
    hoja.append(
        [
            "Factura electrónica",
            "CUFE-X",
            "1",
            "FE",
            "21-01-2026",
            "1",
            "X",
            empresa.nit,
            "SINTEL",
            0,
            1,
        ]
    )
    buf = io.BytesIO()
    libro.save(buf)

    r = NotasCreditoVentaService.importar_reporte_dian(buf.getvalue(), "reporte.xlsx")
    assert r == {"notas_en_reporte": 2, "ya_en_erp": 0, "agregadas": 2, "ya_listadas": 0}
    assert (
        NotasCreditoVentaService.importar_reporte_dian(buf.getvalue())["ya_listadas"] == 2
    )  # idempotente
    ventas = NotasCreditoVentaService.listado(naturaleza="VENTA")
    compras = NotasCreditoVentaService.listado(naturaleza="COMPRA")
    assert [f["estado"] for f in ventas["filas"]] == ["SIN_XML"]
    assert (
        compras["filas"][0]["numero"] == "4NEP6437" and compras["filas"][0]["tercero"] == "M SIERRA"
    )
    assert ventas["conteo"] == {"VENTA": 1, "COMPRA": 1}
    assert not NotaCredito.objects.exists()  # el reporte no crea documentos fiscales

    # llega el XML de la nota de venta: se vincula y el registro SIN_XML desaparece
    _factura_venta(empresa, sede)
    [c] = NotasCreditoVentaService.cargar([("nc137.xml", b"<nc/>")])
    assert c.estado == CargaNotaCredito.Estado.VINCULADA
    assert not CargaNotaCredito.objects.filter(estado="SIN_XML", naturaleza="VENTA").exists()


@pytest.mark.django_db
def test_api_asociar_solo_admin(parser, api_admin, api_operador, empresa, sede):
    xml = NC_SIN_REFERENCIA.format(nit=empresa.nit, cola="G" * 40).encode()
    [c] = NotasCreditoVentaService.cargar([("NC-1-38.xml", xml)])
    cuerpo = {"factura_numero": "FST316", "motivo": "La nota dice: factura 316 (soporte Siigo)."}
    assert api_operador.post(f"{URL}{c.uuid}/asociar/", cuerpo, format="json").status_code == 403
    r = api_admin.post(f"{URL}{c.uuid}/asociar/", cuerpo, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["estado"] == "PENDIENTE_FACTURA"
    assert api_admin.get(URL + "?naturaleza=COMPRA").json()["naturaleza"] == "COMPRA"


# ── Buscar notas credito en el correo (mail digester) ──────────────────────────────────────────
@pytest.fixture
def buzon(empresa):
    from apps.empresa.services.business_service import MailInboxConfigService

    return MailInboxConfigService.crear(
        {"nombre": "Buzon", "imap_host": "imap.test", "imap_username": "u", "imap_password": "x"}
    )


def _candidato(buzon, contenido, numero, emisor, cufe, **extra):
    from apps.facturas.models import MailIngestionCandidate, MailIngestionRun

    run = MailIngestionRun.objects.create(task_id=f"t-{numero}", mailbox_config=buzon)
    return MailIngestionCandidate.objects.create(
        run=run,
        sha256=f"sha-{numero}",
        xml_text=contenido,
        source_filename=f"{numero}.xml",
        numero=numero,
        emisor_nit=emisor,
        cufe=cufe,
        status="READY",
        **extra,
    )


@pytest.mark.django_db
def test_correo_lista_las_notas_de_la_bandeja_y_carga_las_emitidas(parser, buzon, empresa, sede):
    from apps.facturas.models import MailIngestionCandidate
    from apps.ventas.services.notas_credito_correo_service import NotasCreditoCorreoService as C

    _factura_venta(empresa, sede)
    emitida = _candidato(buzon, "<nc/>", "NC137", empresa.nit, CUDE_NC)
    _candidato(buzon, "<CreditNote>prov</CreditNote>", "NC9", "800999111", "CUDE-PROV-" + "H" * 40)
    _candidato(
        buzon, "<Invoice>fv</Invoice>", "FV1", empresa.nit, "CUFE-OTRA"
    )  # no es nota: no se lista

    lista = C.candidatos()
    assert lista["total"] == 2 and lista["emitidas"] == 1 and lista["recibidas"] == 1

    r = C.importar([str(emitida.uuid)])
    assert r["resumen"] == {"VINCULADA": 1}
    emitida.refresh_from_db()
    assert emitida.status == MailIngestionCandidate.Status.IMPORTED
    assert C.candidatos()["total"] == 1  # la emitida ya esta en el ERP
    assert C.candidatos(solo_pendientes=False)["total"] == 2

    proveedor = MailIngestionCandidate.objects.get(numero="NC9")
    assert C.importar([str(proveedor.uuid)])["resumen"] == {"RECIBIDA": 1}


@pytest.mark.django_db
def test_correo_buscar_lanza_un_escaneo_por_buzon_y_permisos(
    buzon, api_operador, api_visor, monkeypatch
):
    from apps.facturas.services import mail_ingestion_service

    llamadas = []

    def falso(**kw):
        llamadas.append(kw)
        return "scan-1", None

    monkeypatch.setattr(mail_ingestion_service, "iniciar_escaneo", falso)
    assert api_visor.get(URL + "correo/buzones/").status_code == 403
    r = api_operador.post(
        URL + "correo/buscar/", {"desde": "2025-01-01", "hasta": "2025-12-31"}, format="json"
    )
    assert r.status_code == 202, r.content
    assert r.json()["escaneos"][0]["scan_id"] == "scan-1"
    assert llamadas[0]["date_from"].isoformat() == "2025-01-01" and llamadas[0]["tipo"] == "mes"
    malo = api_operador.post(
        URL + "correo/buscar/", {"desde": "2025-12-31", "hasta": "2025-01-01"}, format="json"
    )
    assert malo.status_code in (400, 422)
