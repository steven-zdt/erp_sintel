"""services/maildigester: deteccion de UBL, descompresion y pipeline (sin BD ni red)."""

import pytest

from services.maildigester import ArchiveExpansionError, PathTraversalError
from services.maildigester.archives import expand_archive
from services.maildigester.detectors import (
    extract_xml_from_attacheddocument,
    guess_file_kind,
    is_ubl_invoice,
)
from services.maildigester.pipeline import _collect_from_messages
from tests.mail_fakes import FakeIMAPClient, adjunto, attached_document, ubl, zip_bytes

CONFIG = {"max_attachment_mb": 1, "mark_as_seen": True}


@pytest.mark.parametrize(
    "nombre,ctype,contenido,esperado",
    [
        ("f.XML", "", b"", "xml"),
        ("lote.zip", "", b"", "zip"),
        ("sin_ext", "", b"PK\x03\x04resto", "zip"),
        ("sin_ext", "", b"Rar!\x1a\x07\x00", "rar"),
        ("sin_ext", "", b"7z\xbc\xaf\x27\x1c", "7z"),
        ("sin_ext", "", b"<?xml version='1.0'?>", "xml"),
        ("sin_ext", "application/x-7z-compressed", b"x", "7z"),
        ("foto.png", "image/png", b"\x89PNG", "other"),
    ],
)
def test_guess_file_kind(nombre, ctype, contenido, esperado):
    assert guess_file_kind(nombre, ctype, contenido) == esperado


def test_is_ubl_invoice():
    assert is_ubl_invoice(ubl("F1", "C1").decode())
    assert not is_ubl_invoice("<Invoice><cbc:ID>1</cbc:ID></Invoice>")  # sin namespace UBL
    assert not is_ubl_invoice("<Pedido/>")


def test_attached_document_extrae_la_factura_embebida():
    interna = ubl("F9", "CUFE9")
    extraidas = extract_xml_from_attacheddocument(attached_document(interna).decode())
    assert len(extraidas) == 1 and "CUFE9" in extraidas[0]
    assert extract_xml_from_attacheddocument(interna.decode()) == []


def test_attached_document_no_resuelve_entidades_externas():
    """XXE: el XML viene de un correo (origen no confiable)."""
    xxe = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        '<AttachedDocument xmlns="urn:oasis:names:specification:ubl:schema:xsd:AttachedDocument-2">'
        "<EmbeddedDocumentBinaryObject>&x;</EmbeddedDocumentBinaryObject></AttachedDocument>"
    )
    assert extract_xml_from_attacheddocument(xxe) == []


def test_zip_expande_y_salta_rutas_peligrosas():
    contenido = zip_bytes({"a/f1.xml": b"<x/>", "../evil.xml": b"<x/>", "notas.txt": b"hola"})
    archivos = expand_archive({"filename": "lote.zip", "guessed_type": "zip", "content": contenido})
    assert {a["filename"] for a in archivos} == {"a/f1.xml", "notas.txt"}
    assert {a["guessed_type"] for a in archivos if a["filename"] == "a/f1.xml"} == {"xml"}


def test_zip_nombre_con_traversal_rechazado():
    with pytest.raises(PathTraversalError):
        expand_archive({"filename": "../x.zip", "guessed_type": "zip", "content": b""})


def test_zip_corrupto():
    with pytest.raises(ArchiveExpansionError, match="corrupto"):
        expand_archive({"filename": "x.zip", "guessed_type": "zip", "content": b"PK\x03\x04basura"})


@pytest.mark.parametrize("tipo", ["rar", "7z"])
def test_rar_y_7z_no_soportados_dan_error_claro(tipo):
    """Regresion del CRM: daba UnboundLocalError (zipfile importado solo en la rama ZIP)."""
    with pytest.raises(ArchiveExpansionError, match="no está implementada"):
        expand_archive({"filename": f"x.{tipo}", "guessed_type": tipo, "content": b"x"})


def test_pipeline_detecta_xml_directo_zip_y_attached_document():
    cliente = FakeIMAPClient(
        {
            1: [adjunto("f1.xml", ubl("F1", "C1"))],
            2: [adjunto("lote.zip", zip_bytes({"f2.xml": ubl("F2", "C2")}), "application/zip")],
            3: [adjunto("ad.xml", attached_document(ubl("F3", "C3")))],
            4: [adjunto("pedido.xml", b"<Pedido/>")],  # XML que no es factura
            5: [],  # correo sin adjuntos
        }
    )
    mensajes = cliente.fetch_messages_by_uid()
    items = _collect_from_messages(cliente, CONFIG, mensajes, None)

    assert [i["source_email_id"] for i in items] == ["1", "2", "3"]
    assert [i["metadata"]["tipo_origen"] for i in items] == [
        "direct_xml",
        "direct_xml",
        "attached_document",
    ]
    assert items[1]["source_filename"] == "f2.xml"
    assert items[0]["metadata"]["asunto"] == "Factura 1"
    # mark_as_seen: se finalizan los mensajes con adjuntos procesados.
    assert set(cliente.finalizados) >= {1, 2, 3}


def test_pipeline_salta_adjuntos_grandes_y_reporta_rar():
    grande = ubl("FG", "CG") + b" " * (1024 * 1024)
    cliente = FakeIMAPClient(
        {
            1: [adjunto("grande.xml", grande)],
            2: [adjunto("viejo.rar", b"Rar!\x1a\x07\x00", "application/x-rar-compressed")],
        }
    )
    eventos = []
    items = _collect_from_messages(
        cliente,
        CONFIG,
        cliente.fetch_messages_by_uid(),
        None,
        on_event=lambda ev, det: eventos.append((ev, det["filename"])),
    )
    assert items == []
    assert eventos == [("unsupported_archive", "viejo.rar")]


def test_pipeline_respeta_la_cancelacion():
    cliente = FakeIMAPClient({1: [adjunto("f1.xml", ubl("F1", "C1"))]})
    items = _collect_from_messages(
        cliente, CONFIG, cliente.fetch_messages_by_uid(), None, should_abort=lambda: True
    )
    assert items == []
