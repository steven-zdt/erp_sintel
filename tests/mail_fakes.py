"""
Buzon IMAP falso y generador de UBL para los tests de la ingesta por correo (Fase 6).

FakeIMAPClient implementa el mismo contrato que RealIMAPClient sobre un dict
uid -> adjuntos; se inyecta con `patch("services.maildigester.pipeline.RealIMAPClient", ...)`.
"""

from __future__ import annotations

import base64
import io
import zipfile

from apps.facturas.tests.test_ingesta_ubl import XML_SAMPLE

NIT_EMPRESA = "900123456"  # el del fixture `empresa` (emisor del XML_SAMPLE)
NIT_CLIENTE = "901999888"
UBL_NS = b'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '


def cufe(tag: str) -> str:
    """CUFE de largo realista (fast_get_cufe exige >= 20 caracteres; los reales tienen 96)."""
    return f"CUFE{tag}".ljust(40, "0")


def ubl(numero: str, cufe: str, emisor: str = NIT_EMPRESA, receptor: str = NIT_CLIENTE) -> bytes:
    """Factura UBL 2.1 sintetica (con el namespace Invoice-2 que exige is_ubl_invoice)."""
    return (
        XML_SAMPLE.replace(b"<Invoice ", b"<Invoice " + UBL_NS, 1)
        # Las facturas DIAN reales traen LineExtensionAmount en LegalMonetaryTotal;
        # sin el, el parser universal deja subtotal 0 (todo el total queda como IVA).
        .replace(
            b"<cbc:TaxExclusiveAmount>",
            b"<cbc:LineExtensionAmount>100000.00</cbc:LineExtensionAmount><cbc:TaxExclusiveAmount>",
            1,
        )
        .replace(b"<cbc:ID>F001</cbc:ID>", f"<cbc:ID>{numero}</cbc:ID>".encode(), 1)
        .replace(b"1234567890ABCDEFGHIJKLMN", cufe.encode())
        .replace(b"900123456", b"__EMISOR__")
        .replace(b"901999888", receptor.encode())
        .replace(b"__EMISOR__", emisor.encode())
    )


def attached_document(inner: bytes) -> bytes:
    """AttachedDocument DIAN con la factura embebida en base64."""
    return (
        b'<?xml version="1.0"?><AttachedDocument '
        b'xmlns="urn:oasis:names:specification:ubl:schema:xsd:AttachedDocument-2" '
        b'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2" '
        b'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2">'
        b"<cac:Attachment><cac:ExternalReference>"
        b'<cbc:EmbeddedDocumentBinaryObject encodingCode="base64" mimeCode="text/xml">'
        + base64.b64encode(inner)
        + b"</cbc:EmbeddedDocumentBinaryObject></cac:ExternalReference></cac:Attachment>"
        b"</AttachedDocument>"
    )


def zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def adjunto(filename: str, content: bytes, content_type: str = "application/xml") -> dict:
    return {
        "filename": filename,
        "content_type": content_type,
        "size_bytes": len(content),
        "content": content,
    }


class FakeIMAPClient:
    """Buzon en memoria: {uid: [adjuntos]}. Registra los mensajes finalizados."""

    def __init__(
        self,
        mensajes: dict[int, list[dict]],
        remitentes: dict[int, str] | None = None,
        partes_omitidas: dict[int, list[dict]] | None = None,
    ):
        self.mensajes = mensajes
        self.remitentes = remitentes or {}  # uid -> remitente (por defecto proveedor@example.com)
        self.partes_omitidas = partes_omitidas or {}  # uid -> partes que el cliente real no entrego
        self.finalizados: list[int] = []
        self.conexiones = 0
        self.descargados: list[
            int
        ] = []  # uids cuyos adjuntos se pidieron: mide la memoria de escaneo
        self.filtros_pedidos: list[str | None] = []

    def __call__(self):  # se usa como fabrica en lugar de la clase RealIMAPClient
        return self

    def connect(self, config):
        self.conexiones += 1

    def disconnect(self):
        pass

    def _msg(self, uid):
        return {
            "id": str(uid),
            "uid": uid,
            "subject": f"Factura {uid}",
            "from": self.remitentes.get(uid, "proveedor@example.com"),
            "date": "Mon, 15 Jan 2024 10:30:00 +0000",
        }

    def fetch_messages_by_uid(self, start_uid=None, batch_size=100):
        uids = sorted(u for u in self.mensajes if start_uid is None or u > start_uid)
        return [self._msg(u) for u in uids[:batch_size]]

    def fetch_messages_by_date_range(self, date_from=None, date_to=None, limit=200):
        return [self._msg(u) for u in sorted(self.mensajes)[:limit]]

    def search_uids_by_date_range(self, date_from=None, date_to=None, from_contains=None):
        self.filtros_pedidos.append(from_contains)
        if not from_contains:
            return sorted(self.mensajes)
        texto = from_contains.lower()
        return sorted(
            u
            for u in self.mensajes
            if texto in self._msg(u)["from"].lower() or texto in self._msg(u)["subject"].lower()
        )

    def fetch_messages_by_uid_list(self, uids):
        return [self._msg(u) for u in uids if u in self.mensajes]

    def get_attachments(self, message):
        self.descargados.append(message["uid"])
        if message["uid"] in self.partes_omitidas:
            message["_partes_omitidas"] = self.partes_omitidas[message["uid"]]
        return self.mensajes[message["uid"]]

    def finalize(self, message, *, mark_as_seen=False, move_to=None):
        self.finalizados.append(message["uid"])
