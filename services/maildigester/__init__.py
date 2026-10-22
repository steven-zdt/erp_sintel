"""
MailDigester: lectura de buzones de correo para la ingesta de facturas (Fase 6).

Libreria sin modelos. Las credenciales salen SOLO de
`apps.empresa.services.mailbox_provider.get_mailbox_config()`.

- schemas.py: DTOs (MailboxConfigDTO, AttachmentDTO, InvoiceXMLDTO, ...)
- inbox_client.py: RealIMAPClient (imaplib) y StubInboxClient
- connection_test.py: prueba de conexion sin persistir nada
- extractors.py / archives.py (ZIP; RAR/7z se reportan como no soportados) /
  detectors.py (UBL Invoice/CreditNote y AttachedDocument)
- pipeline.py: buzon -> mensajes -> adjuntos -> XML UBL (sin persistir)
- tasks.py: tareas Celery (no se importa aqui: evita ciclos con apps.*)
- exceptions.py: excepciones del dominio
"""

from .connection_test import maildigester_test_connection
from .exceptions import (
    ArchiveExpansionError,
    AttachmentTooLarge,
    InvalidXMLDocument,
    MailboxConnectionError,
    MailDigesterError,
    MimeTypeMismatch,
    PathTraversalError,
)
from .inbox_client import InboxClient, RealIMAPClient, StubInboxClient
from .schemas import AttachmentDTO, ExtractedFileDTO, InvoiceXMLDTO, MailboxConfigDTO

__all__ = [
    "maildigester_test_connection",
    "MailboxConfigDTO",
    "AttachmentDTO",
    "ExtractedFileDTO",
    "InvoiceXMLDTO",
    "MailDigesterError",
    "MailboxConnectionError",
    "AttachmentTooLarge",
    "ArchiveExpansionError",
    "InvalidXMLDocument",
    "PathTraversalError",
    "MimeTypeMismatch",
    "InboxClient",
    "RealIMAPClient",
    "StubInboxClient",
]
