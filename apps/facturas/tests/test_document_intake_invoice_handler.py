"""
Document Intake Service (Fase 6, paso 6.2): ReceivedDocument -> DocumentDispatcher ->
InvoiceHandler -> FacturaBusinessService.guardar_desde_dto() hasta una Factura real.

A diferencia del CRM, usa un UBL sintetico (el CRM usaba un XML real de un tercero)
y la empresa singleton (sin metadata["empresa_id"]).
"""

from unittest.mock import patch

import pytest

from apps.compras.document_intake.purchase_handler import PurchaseDocumentHandler
from apps.empresa.models import Empresa
from apps.facturas.document_intake.invoice_handler import InvoiceHandler
from apps.facturas.models import Factura
from apps.facturas.tests.test_ingesta_ubl import XML_SAMPLE
from services.document_intake import (
    DocumentDispatcher,
    DocumentSource,
    ProcessingStatus,
    ReceivedDocument,
    dispatcher,
)

pytestmark = pytest.mark.django_db

CUFE = "1234567890ABCDEFGHIJKLMN"  # el del XML_SAMPLE (emisor 900123456)


@pytest.fixture
def intake():
    """Dispatcher aislado: no depende del registro global."""
    d = DocumentDispatcher()
    for tipo in ("invoice", "creditnote", "debitnote"):
        d.register(tipo, InvoiceHandler())
    return d


def _documento(**extra) -> ReceivedDocument:
    return ReceivedDocument(
        **{
            "source": DocumentSource.EMAIL,
            "content": XML_SAMPLE,
            "filename": "factura.xml",
            "mime_type": "application/xml",
            "document_type": "invoice",
            **extra,
        }
    )


def test_dispatch_persiste_factura_real(intake, empresa):
    result = intake.dispatch(_documento())

    assert result.status == ProcessingStatus.SUCCESS, result.errors
    assert result.ok
    assert (result.domain, result.handler) == ("facturas", "InvoiceHandler")
    assert result.metadata["cufe"] == CUFE
    factura = Factura.objects.get()
    assert factura.cufe == CUFE
    assert str(factura.uuid) == result.metadata["uuid"]
    # La empresa del fixture (NIT 900123456) es el emisor del XML.
    assert factura.naturaleza == Factura.Naturaleza.VENTA == result.metadata["naturaleza"]


def test_dispatch_dos_veces_es_idempotente(intake, empresa):
    doc = _documento()
    assert intake.dispatch(doc).status == ProcessingStatus.SUCCESS
    segundo = intake.dispatch(doc)
    assert segundo.status == ProcessingStatus.DUPLICATE
    assert segundo.ok
    assert Factura.objects.count() == 1


def test_tipo_con_sufijo_se_rutea_por_la_base(intake, empresa):
    assert intake.dispatch(_documento(document_type="invoice.ubl21")).status == (
        ProcessingStatus.SUCCESS
    )


def test_dto_preparseado_no_se_vuelve_a_parsear(intake, empresa):
    from services.document_ingest.ingest_service import ingest_document

    parsed, _ = ingest_document(content=XML_SAMPLE, filename="f.xml", kind_hint="xml")
    with patch("services.document_ingest.ingest_service.ingest_document") as reparseo:
        result = intake.dispatch(_documento(metadata={"dto": parsed["dto"]}))
    assert result.status == ProcessingStatus.SUCCESS, result.errors
    reparseo.assert_not_called()


def test_tipo_sin_handler_requiere_revision(intake, empresa):
    result = intake.dispatch(_documento(document_type="gasto"))
    assert result.status == ProcessingStatus.REQUIRES_REVIEW
    assert "no_handler_for_type:gasto" in result.errors
    assert not Factura.objects.exists()


def test_sin_tipo_es_invalido(intake):
    result = intake.dispatch(_documento(document_type=None))
    assert result.status == ProcessingStatus.INVALID
    assert result.errors == ["missing_document_type"]


def test_sin_empresa_configurada_es_invalido_con_mensaje(intake):
    result = intake.dispatch(_documento())
    assert result.status == ProcessingStatus.INVALID
    assert result.errors == ["No hay ninguna empresa configurada."]
    assert not Factura.objects.exists()


def test_nit_ajeno_es_invalido_con_mensaje_real(intake):
    """Regresion del CRM: el rechazo (ValidationError) se reportaba FAILED."""
    Empresa.objects.create(razon_social="Otra SAS", nit="800111222", direccion="X")
    result = intake.dispatch(_documento())
    assert result.status == ProcessingStatus.INVALID
    assert "no coincide con el emisor ni con el receptor" in result.errors[0]
    assert not Factura.objects.exists()


def test_rechazo_422_sin_message_usa_error(intake, empresa):
    """Regresion del CRM: los 422 que solo traen `error` se reportaban con el texto 'error'."""
    with patch(
        "apps.facturas.services.business_service.FacturaBusinessService.guardar_desde_dto",
        return_value=({"error": "Ya existe una Nota de Crédito asociada a esta factura."}, 422),
    ):
        result = intake.dispatch(_documento())
    assert result.status == ProcessingStatus.INVALID
    assert result.errors == ["Ya existe una Nota de Crédito asociada a esta factura."]


def test_contenido_no_xml_es_invalido(intake, empresa):
    result = intake.dispatch(_documento(content=b"esto no es un XML"))
    assert result.status == ProcessingStatus.INVALID
    assert not Factura.objects.exists()


def test_excepcion_al_persistir_es_failed(intake, empresa):
    with patch(
        "apps.facturas.services.business_service.FacturaBusinessService.guardar_desde_dto",
        side_effect=RuntimeError("bd caida"),
    ):
        result = intake.dispatch(_documento())
    assert result.status == ProcessingStatus.FAILED
    assert result.errors == ["bd caida"]


def test_dispatcher_convierte_excepcion_del_handler_en_failed():
    class Roto:
        def can_handle(self, document):
            return True

        def handle(self, document):
            raise ValueError("explota")

    d = DocumentDispatcher()
    d.register("invoice", Roto())
    result = d.dispatch(_documento())
    assert result.status == ProcessingStatus.FAILED
    assert (result.handler, result.errors) == ("Roto", ["explota"])


def test_registro_global_desde_ready():
    assert {"invoice", "creditnote", "debitnote", "purchase_document"} <= set(
        dispatcher.registered_types()
    )
    assert isinstance(dispatcher.get_handler("invoice"), InvoiceHandler)
    assert isinstance(dispatcher.get_handler("purchase_document"), PurchaseDocumentHandler)


def test_handler_de_compras_requiere_revision_sin_persistir():
    result = dispatcher.dispatch(_documento(document_type="purchase_document"))
    assert result.status == ProcessingStatus.REQUIRES_REVIEW
    assert result.domain == "compras"
    assert not result.ok
    assert result.warnings
