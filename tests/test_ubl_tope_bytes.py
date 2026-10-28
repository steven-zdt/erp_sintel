"""S3: el parser UBL (huge_tree=True) rechaza el XML que supera el tope ANTES de parsearlo."""

import pytest

from apps.facturas.utils import ubl_parser

XML = b'<?xml version="1.0" encoding="UTF-8"?><Invoice><a>x</a></Invoice>'


def test_xml_dentro_del_tope_se_parsea():
    assert ubl_parser._parse_xml(XML).tag == "Invoice"


def test_el_tope_real_es_mayor_que_el_limite_de_subida_http():
    from django.conf import settings

    assert ubl_parser.MAX_UBL_BYTES > settings.DATA_UPLOAD_MAX_MEMORY_SIZE


@pytest.mark.parametrize("entrada", [XML, XML.decode()], ids=["bytes", "str"])
def test_xml_sobre_el_tope_se_rechaza_sin_parsear(monkeypatch, entrada):
    monkeypatch.setattr(ubl_parser, "MAX_UBL_BYTES", len(XML) - 1)
    monkeypatch.setattr(
        ubl_parser.etree,
        "fromstring",
        lambda *a, **k: pytest.fail("no debe parsear un XML sobre el tope"),
    )
    with pytest.raises(ValueError, match="supera el maximo"):
        ubl_parser._parse_xml(entrada)


def test_xml_justo_en_el_tope_pasa(monkeypatch):
    monkeypatch.setattr(ubl_parser, "MAX_UBL_BYTES", len(XML))
    assert ubl_parser._parse_xml(XML).tag == "Invoice"


def test_attached_document_grande_se_rechaza_antes_del_iterparse(monkeypatch):
    attached = b'<AttachedDocument xmlns="urn:x"><a/></AttachedDocument>'
    root = ubl_parser._parse_xml(attached)
    # fuerza la rama iterparse (>2 MB) con un tope bajo
    monkeypatch.setattr(ubl_parser, "MAX_UBL_BYTES", 10)
    grande = attached + b" " * 2_100_000
    with pytest.raises(ValueError, match="supera el maximo"):
        ubl_parser._extraer_invoice_desde_attached_document(root, xml_bytes=grande)
