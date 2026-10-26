"""
Pipeline principal de ingesta de facturas desde correo.

Orquesta el flujo completo: conexión → mensajes → adjuntos → descompresión →
detección UBL → retorno de XMLs listos para importar.

WARNING: FASE 1: Solo estructura y contratos, sin persistencia ni llamadas a ORM/DRF.
WARNING: SSoT: La persistencia real se hace en apps.facturas.services (Fase 2+).
WARNING: UID IMAP: Soporta procesamiento por UIDs para histórico completo + incremental.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from .archives import expand_archive, is_supported_archive
from .detectors import extract_xml_from_attacheddocument, guess_file_kind, is_ubl_invoice
from .exceptions import MailboxConnectionError
from .inbox_client import RealIMAPClient
from .schemas import InvoiceXMLDTO, MailboxConfigDTO

if TYPE_CHECKING:
    from .inbox_client import InboxClient


def collect_invoice_xml_from_mailbox(
    config: MailboxConfigDTO,
    *,
    limit_messages: int = 50,
    naturaleza: str | None = None,
    inbox_client: InboxClient | None = None,
) -> list[InvoiceXMLDTO]:
    """
    Pipeline principal: de correos → XMLs listos para importar.

    Flujo:
    1) Conecta a la bandeja de correo
    2) Obtiene mensajes (hasta limit_messages)
    3) Extrae adjuntos de cada mensaje
    4) Si son archivos comprimidos (ZIP/RAR/7z), los expande
    5) Detecta XML UBL (o AttachedDocument) y extrae Invoice(s)
    6) Retorna lista de InvoiceXMLDTO (sin persistir)

    WARNING: FASE 1: No persiste ni llama ORM. No llama vistas DRF.
    WARNING: SSoT: La persistencia real se hace en apps.facturas.services
    (se invocará en Fase 2+ desde Core API o tareas Celery).

    WARNING: IDEMPOTENCIA: En Fase 2+ se implementará hash SHA256 para evitar duplicados.
    WARNING: NATURALEZA: Si no se especifica, se determina automáticamente desde el XML UBL.

    Args:
        config: Configuración de conexión al buzón
        limit_messages: Número máximo de mensajes a procesar (default: 50)
        naturaleza: Naturaleza de las facturas (VENTA|COMPRA, opcional - se determina desde XML)
        inbox_client: Cliente de buzón (si None, usa StubInboxClient)

    Returns:
        Lista de InvoiceXMLDTO con XMLs listos para importar

    Raises:
        MailboxConnectionError: Si no se puede conectar al buzón
        InvalidXMLDocument: Si ningún XML es válido (opcional, puede retornar lista vacía)

    Ejemplo:
        config = {
            "host": "imap.gmail.com",
            "port": 993,
            "protocol": "imap",
            "ssl": True,
            "username": "facturas@empresa.com",
            "password": "secret",
            "mailbox": "INBOX",
            "max_attachment_mb": 50
        }
        xmls = collect_invoice_xml_from_mailbox(config, limit_messages=10, naturaleza="VENTA")
        # Retorna: [InvoiceXMLDTO(source_email_id="msg_1", xml_text="...", ...), ...]
    """
    # Usar cliente proporcionado, o RealIMAPClient si no se especifica (en producción).
    # En desarrollo/testing, se puede pasar StubInboxClient explícitamente.
    client = RealIMAPClient() if inbox_client is None else inbox_client

    # 1) Conectar
    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e

    try:
        # 2) Obtener mensajes
        messages = client.fetch_messages(limit=limit_messages)
        # 3-8) Adjuntos -> expansion -> deteccion UBL -> finalizar (logica compartida)
        return _collect_from_messages(client, config, messages, naturaleza)

    finally:
        # Siempre desconectar
        client.disconnect()


def _collect_from_messages(
    client: InboxClient,
    config: MailboxConfigDTO,
    messages: list[dict],
    naturaleza: str | None,
    should_abort: Callable[[], bool] | None = None,
    on_event: Callable[[str, dict], None] | None = None,
) -> list[InvoiceXMLDTO]:
    """
    Logica compartida de procesamiento por mensaje: extraer adjuntos, expandir
    archivos comprimidos, detectar XML UBL y finalizar (marcar leido/mover).

    Extraida para que collect_invoice_xml_from_mailbox(),
    collect_invoice_xml_from_mailbox_by_uid() y
    collect_invoice_xml_from_mailbox_by_date_range() no dupliquen la misma
    logica 3 veces (ya estaba duplicada 2 veces antes de agregar la tercera
    variante por rango de fechas -- momento natural para unificarla).

    Args:
        on_event: callback opcional (evento: str, detalle: dict) -> None, para
            reportar eventos que de otro modo se pierden en silencio (ej. un
            adjunto RAR/7z que coincide con is_supported_archive() por
            extension pero expand_archive() no puede procesar porque la
            libreria real (rarfile/py7zr) no esta instalada -- HALLAZGO REAL
            MD-09: antes el "except Exception: continue" de mas abajo hacia
            desaparecer el adjunto sin dejar rastro). Default None preserva el
            comportamiento exacto de los 2 llamadores existentes
            (collect_invoice_xml_from_mailbox/_by_uid), que no lo pasan.
    """
    invoice_xmls: list[InvoiceXMLDTO] = []

    for message in messages:
        # Verificar cancelación cooperativa
        if should_abort and should_abort():
            break

        msg_id = message.get("id", "unknown")
        # Header Message-ID (RFC 5322): identifica el correo aunque cambie de UID/carpeta. `id` es el UID de IMAP.
        em = message.get("_email_message")
        msg_message_id = (
            (em.get("Message-ID") if em is not None else None) or message.get("message_id") or ""
        ).strip()
        msg_subject = message.get("subject", "")
        msg_from = message.get("from", "")
        msg_date = message.get("date", "")

        try:
            # 4) Extraer adjuntos
            attachments = client.get_attachments(message)

            if not attachments:
                continue  # Mensaje sin adjuntos relevantes

            # 5) Procesar cada adjunto
            for attachment_index, attachment in enumerate(attachments):
                # Verificar cancelación cooperativa entre archivos
                if should_abort and should_abort():
                    break

                filename = attachment["filename"]
                content = attachment["content"]
                content_type = attachment["content_type"]
                size_bytes = attachment["size_bytes"]

                # Validar tamaño
                max_mb = config.get("max_attachment_mb", 50)
                max_bytes = max_mb * 1024 * 1024
                if size_bytes > max_bytes:
                    continue  # Saltar adjuntos muy grandes

                # Adivinar tipo de archivo
                file_kind = guess_file_kind(filename, content_type, content)

                # 6) Si es archivo comprimido, expandirlo
                if file_kind in ("zip", "rar", "7z"):
                    if not is_supported_archive(filename, content_type):
                        continue

                    try:
                        archive_file = {
                            "filename": filename,
                            "guessed_type": file_kind,
                            "size_bytes": size_bytes,
                            "content": content,
                        }
                        extracted_files = expand_archive(archive_file)

                        # Procesar cada archivo extraído
                        for extracted in extracted_files:
                            if should_abort and should_abort():
                                break

                            _process_file_for_invoice(
                                extracted,
                                msg_id,
                                filename,  # archivo origen
                                msg_subject,
                                msg_from,
                                msg_date,
                                naturaleza,
                                invoice_xmls,
                                message_id=msg_message_id,
                                attachment_index=attachment_index,
                            )
                    except Exception as exc:
                        # WARNING: MD-09: reportar explicitamente en vez de
                        # perder el adjunto en silencio (ej. RAR/7z sin la
                        # libreria real instalada -- ver docstring de on_event).
                        if on_event:
                            on_event(
                                "unsupported_archive",
                                {
                                    "source_email_id": msg_id,
                                    "filename": filename,
                                    "file_kind": file_kind,
                                    "message": str(exc),
                                },
                            )
                        continue

                # 7) Si es XML directo, procesarlo
                elif file_kind == "xml":
                    _process_file_for_invoice(
                        {
                            "filename": filename,
                            "guessed_type": "xml",
                            "size_bytes": size_bytes,
                            "content": content,
                        },
                        msg_id,
                        filename,
                        msg_subject,
                        msg_from,
                        msg_date,
                        naturaleza,
                        invoice_xmls,
                        message_id=msg_message_id,
                        attachment_index=attachment_index,
                    )

            # 8) Finalizar mensaje (marcar como leído, mover, etc.)
            if config.get("mark_as_seen", False) or config.get("move_processed_to"):
                client.finalize(
                    message,
                    mark_as_seen=config.get("mark_as_seen", False),
                    move_to=config.get("move_processed_to"),
                )

        except Exception:
            # Log error pero continuar con otros mensajes
            continue

    return invoice_xmls


def collect_invoice_xml_from_mailbox_by_uid(
    config: MailboxConfigDTO,
    *,
    start_uid: int | None = None,
    batch_size: int = 100,
    naturaleza: str | None = None,
    inbox_client: InboxClient | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> tuple[list[InvoiceXMLDTO], int | None]:
    """
    Pipeline principal con procesamiento por UIDs IMAP (histórico + incremental).

    WARNING: UID IMAP: Los UIDs son únicos y persistentes por buzón (no cambian al eliminar mensajes).
    Permite procesamiento incremental eficiente sin reprocesar correos ya examinados.

    Flujo:
    1) Conecta a la bandeja de correo
    2) Obtiene mensajes por UID (desde start_uid+1 hasta batch_size mensajes)
    3) Extrae adjuntos de cada mensaje
    4) Si son archivos comprimidos (ZIP/RAR/7z), los expande
    5) Detecta XML UBL (o AttachedDocument) y extrae Invoice(s)
    6) Retorna lista de InvoiceXMLDTO y el último UID procesado

    WARNING: MODOS:
    - Histórico completo: start_uid=None → procesa desde UID 1
    - Incremental: start_uid=N → procesa solo UIDs > N

    WARNING: CANCELACIÓN COOPERATIVA: Si should_abort() retorna True, detiene el procesamiento.

    Args:
        config: Configuración de conexión al buzón
        start_uid: UID inicial (None = histórico completo desde UID 1)
        batch_size: Número máximo de mensajes por lote (default: 100)
        naturaleza: Naturaleza de las facturas (VENTA|COMPRA, opcional - se determina desde XML)
        inbox_client: Cliente de buzón (si None, usa RealIMAPClient)
        should_abort: Función callback para verificar cancelación cooperativa (opcional)

    Returns:
        Tupla (lista de InvoiceXMLDTO, último_uid_procesado)
        - último_uid_procesado: None si no se procesó ningún mensaje, int si se procesaron

    Raises:
        MailboxConnectionError: Si no se puede conectar al buzón
    """
    # Usar cliente proporcionado, o RealIMAPClient si no se especifica
    client = RealIMAPClient() if inbox_client is None else inbox_client

    # 1) Conectar
    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e

    try:
        # 2) Obtener mensajes por UID
        if not hasattr(client, "fetch_messages_by_uid"):
            # Fallback a método legacy si el cliente no soporta UIDs
            messages = client.fetch_messages(limit=batch_size)
            last_uid = None
        else:
            messages = client.fetch_messages_by_uid(start_uid=start_uid, batch_size=batch_size)
            # Extraer último UID procesado
            if messages:
                last_uid = max(msg.get("uid") for msg in messages if msg.get("uid"))
            else:
                last_uid = start_uid  # No hay mensajes nuevos

        # 3-8) Adjuntos -> expansion -> deteccion UBL -> finalizar (logica compartida)
        invoice_xmls = _collect_from_messages(
            client, config, messages, naturaleza, should_abort=should_abort
        )
        return invoice_xmls, last_uid

    finally:
        # Siempre desconectar
        client.disconnect()


def count_pending_messages_by_uid(
    config: MailboxConfigDTO,
    *,
    start_uid: int | None = None,
    inbox_client: InboxClient | None = None,
) -> int | None:
    """
    Cuenta cuántos mensajes hay a partir de start_uid, SIN descargarlos ni
    procesarlos -- barato incluso con cientos/miles de mensajes.

    WARNING: PROPOSITO: collect_invoice_xml_from_mailbox_by_uid() trunca el
    resultado a batch_size (ej. 50 en la UI de "Sincronizar Buzón") sin que
    el llamador tenga forma de saber si quedaron mensajes sin revisar. Este
    helper permite informar "quedan N correos por revisar" al usuario, para
    que sepa que debe volver a ejecutar la sincronización para cubrir todo
    el buzón en vez de asumir que el lote mostrado es el total real.

    Args:
        config: Configuración de conexión al buzón
        start_uid: UID de referencia (None = contar histórico completo)
        inbox_client: Cliente de buzón (si None, usa RealIMAPClient)

    Returns:
        Número de mensajes pendientes, o None si el cliente no soporta el
        conteo barato (ej. un stub/mock antiguo) -- el llamador debe tratar
        None como "desconocido", nunca como 0.
    """
    client = RealIMAPClient() if inbox_client is None else inbox_client

    if not hasattr(client, "count_pending_by_uid"):
        return None

    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e

    try:
        return client.count_pending_by_uid(start_uid=start_uid)
    finally:
        client.disconnect()


def search_uids_by_date_range(
    config: MailboxConfigDTO,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    inbox_client: InboxClient | None = None,
) -> list[int]:
    """
    Busca TODOS los UIDs en el rango de fechas, SIN descargar mensajes ni
    truncar en memoria -- a diferencia de collect_invoice_xml_from_mailbox_by_date_range(),
    que SI trunca silenciosamente a `limit_messages` (ver inbox_client.py::
    fetch_messages_by_date_range -- `uid_bytes_list[:limit]`). Esa funcion
    existente queda intacta (sigue siendo lo que usa preview_mail_ingestion());
    esta es una funcion NUEVA, pensada para que el llamador (la tarea Celery de
    busqueda) decida como partir el resultado completo en lotes, en vez de que
    el cliente IMAP decida un tope silencioso.

    Args:
        config: Configuración de conexión al buzón
        date_from: Fecha ISO "YYYY-MM-DD" (inclusive). None = sin límite inferior.
        date_to: Fecha ISO "YYYY-MM-DD" (inclusive). None = sin límite superior.
        inbox_client: Cliente de buzón (si None, usa RealIMAPClient)

    Returns:
        Lista de UIDs (int) en orden ascendente, SIN truncar.

    Raises:
        MailboxConnectionError: Si no se puede conectar o la búsqueda falla
        ValueError: Si ni date_from ni date_to se proporcionan
    """
    if not date_from and not date_to:
        raise ValueError(
            "Debe especificar al menos date_from o date_to para buscar por rango de fechas."
        )

    client = RealIMAPClient() if inbox_client is None else inbox_client

    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e

    try:
        if not hasattr(client, "search_uids_by_date_range"):
            return []
        return client.search_uids_by_date_range(date_from=date_from, date_to=date_to)
    finally:
        client.disconnect()


def collect_invoice_xml_for_uid_batch(
    config: MailboxConfigDTO,
    *,
    uids: list[int],
    naturaleza: str | None = None,
    inbox_client: InboxClient | None = None,
    should_abort: Callable[[], bool] | None = None,
    on_unsupported_archive: Callable[[str, dict], None] | None = None,
) -> list[InvoiceXMLDTO]:
    """
    Procesa un lote EXPLICITO de UIDs (no un rango start_uid/batch_size):
    conecta, descarga exactamente esos mensajes, extrae adjuntos, expande
    comprimidos, detecta XML UBL. Pensada para usarse junto a
    search_uids_by_date_range(): el llamador obtiene la lista completa de
    UIDs una vez, la parte en lotes del tamaño que quiera, y llama a esta
    funcion una vez por lote -- así ningún mensaje queda fuera silenciosamente
    (a diferencia de collect_invoice_xml_from_mailbox_by_date_range()).

    Args:
        config: Configuración de conexión al buzón
        uids: Lista explícita de UIDs a procesar en este lote
        naturaleza: Naturaleza de las facturas (VENTA|COMPRA, opcional)
        inbox_client: Cliente de buzón (si None, usa RealIMAPClient)
        should_abort: Callback de cancelación cooperativa (opcional)
        on_unsupported_archive: Callback (evento, detalle) para reportar
            adjuntos comprimidos que no se pudieron expandir (ej. RAR/7z sin
            la librería instalada) en vez de perderlos en silencio (MD-09).

    Returns:
        Lista de InvoiceXMLDTO encontrados en este lote.

    Raises:
        MailboxConnectionError: Si no se puede conectar al buzón
    """
    if not uids:
        return []

    client = RealIMAPClient() if inbox_client is None else inbox_client

    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e

    try:
        if not hasattr(client, "fetch_messages_by_uid_list"):
            messages = client.fetch_messages(limit=len(uids))
        else:
            messages = client.fetch_messages_by_uid_list(uids)

        return _collect_from_messages(
            client,
            config,
            messages,
            naturaleza,
            should_abort=should_abort,
            on_event=on_unsupported_archive,
        )
    finally:
        client.disconnect()


def collect_invoice_xml_from_mailbox_by_date_range(
    config: MailboxConfigDTO,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    limit_messages: int = 200,
    naturaleza: str | None = None,
    inbox_client: InboxClient | None = None,
    should_abort: Callable[[], bool] | None = None,
) -> tuple[list[InvoiceXMLDTO], int | None]:
    """
    Pipeline con busqueda por rango de fechas IMAP (SINCE/BEFORE), independiente
    del cursor incremental de MailInboxState.last_seen_uid.

    WARNING: PROPOSITO: pensado para busquedas puntuales/exploratorias ("facturas
    de octubre", "la semana pasada") en buzones con mucho historico, donde
    recorrer desde el UID 1 (histórico completo) o seguir el cursor incremental
    no es práctico. NO actualiza last_seen_uid -- lo hace el llamador solo si
    decide que corresponde (por defecto, no corresponde: es una busqueda fuera
    de banda, no un avance del cursor normal).

    Args:
        config: Configuración de conexión al buzón
        date_from: Fecha ISO "YYYY-MM-DD" (inclusive). None = sin límite inferior.
        date_to: Fecha ISO "YYYY-MM-DD" (inclusive). None = sin límite superior.
        limit_messages: Tope de seguridad de mensajes a traer (default: 200)
        naturaleza: Naturaleza de las facturas (VENTA|COMPRA, opcional)
        inbox_client: Cliente de buzón (si None, usa RealIMAPClient)
        should_abort: Función callback para verificar cancelación cooperativa (opcional)

    Returns:
        Tupla (lista de InvoiceXMLDTO, UID máximo visto en el rango -- solo
        informativo, nunca se usa para avanzar el cursor incremental)

    Raises:
        MailboxConnectionError: Si no se puede conectar al buzón
        ValueError: Si ni date_from ni date_to se proporcionan
    """
    if not date_from and not date_to:
        raise ValueError(
            "Debe especificar al menos date_from o date_to para buscar por rango de fechas."
        )

    client = RealIMAPClient() if inbox_client is None else inbox_client

    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e

    try:
        if not hasattr(client, "fetch_messages_by_date_range"):
            # Fallback a método legacy si el cliente no soporta busqueda por fecha
            messages = client.fetch_messages(limit=limit_messages)
        else:
            messages = client.fetch_messages_by_date_range(
                date_from=date_from, date_to=date_to, limit=limit_messages
            )

        last_uid = max((msg.get("uid") for msg in messages if msg.get("uid")), default=None)

        invoice_xmls = _collect_from_messages(
            client, config, messages, naturaleza, should_abort=should_abort
        )
        return invoice_xmls, last_uid

    finally:
        client.disconnect()


def iter_invoice_xml_by_uid(
    config: MailboxConfigDTO,
    *,
    uids: list[int],
    naturaleza: str | None = None,
    inbox_client: InboxClient | None = None,
    should_abort: Callable[[], bool] | None = None,
    on_unsupported_archive: Callable[[str, dict], None] | None = None,
) -> Iterator[tuple[int, list[InvoiceXMLDTO]]]:
    """
    Recorre los mensajes de `uids` UNO A UNO y en el orden dado, con una sola conexion IMAP, y entrega
    (uid, [InvoiceXMLDTO del mensaje]). Quien itera decide cuando parar (p. ej. al llegar al tope de archivos del lote):
    el siguiente mensaje no se descarga hasta que se pide, asi que parar a tiempo no baja correos de mas.

    Usar con `contextlib.closing(...)` para que la conexion se cierre si se corta la iteracion.
    """
    if not uids:
        return
    client = RealIMAPClient() if inbox_client is None else inbox_client
    try:
        client.connect(config)
    except Exception as e:
        raise MailboxConnectionError(f"No se pudo conectar al buzón: {e}") from e
    try:
        for uid in uids:
            if should_abort and should_abort():
                return
            if hasattr(client, "fetch_messages_by_uid_list"):
                messages = client.fetch_messages_by_uid_list([uid])
            else:
                messages = [m for m in client.fetch_messages(limit=len(uids)) if m.get("uid") == uid]
            yield (
                uid,
                _collect_from_messages(
                    client,
                    config,
                    messages,
                    naturaleza,
                    should_abort=should_abort,
                    on_event=on_unsupported_archive,
                ),
            )
    finally:
        client.disconnect()


def _process_file_for_invoice(
    file: dict,
    source_email_id: str,
    source_filename: str,
    msg_subject: str,
    msg_from: str,
    msg_date: str,
    naturaleza: str | None,
    invoice_xmls: list[InvoiceXMLDTO],
    message_id: str = "",
    attachment_index: int | None = None,
) -> None:
    """
    Procesa un archivo (XML o extraído) para detectar Invoice UBL.

    Helper interno del pipeline.

    WARNING: NATURALEZA: Si no se especifica, se determina automáticamente desde el XML UBL.

    Args:
        file: ExtractedFileDTO con el archivo a procesar
        source_email_id: ID del mensaje origen
        source_filename: Nombre del archivo origen (puede ser ZIP)
        msg_subject: Asunto del mensaje
        msg_from: Remitente
        msg_date: Fecha del mensaje
        naturaleza: Naturaleza de la factura (VENTA|COMPRA, opcional - se determina desde XML)
        invoice_xmls: Lista donde agregar InvoiceXMLDTO encontrados
    """
    if file.get("guessed_type") != "xml":
        return

    content = file.get("content", b"")
    if not content:
        return

    # Decodificar a texto (UTF-8 por defecto, con fallback)
    try:
        xml_text = content.decode("utf-8")
    except UnicodeDecodeError:
        try:
            xml_text = content.decode("latin-1")
        except UnicodeDecodeError:
            return  # No se puede decodificar, saltar

    # Verificar si es AttachedDocument
    attached_xmls = extract_xml_from_attacheddocument(xml_text)

    if attached_xmls:
        # Procesar cada Invoice/CreditNote extraído del AttachedDocument
        for invoice_xml in attached_xmls:
            if is_ubl_invoice(invoice_xml):
                # Determinar si es CreditNote o Invoice
                xml_lower = invoice_xml.lower()
                is_creditnote = "<creditnote" in xml_lower or "<credit_note" in xml_lower

                invoice_xmls.append(
                    InvoiceXMLDTO(
                        source_email_id=source_email_id,
                        source_filename=source_filename,
                        xml_text=invoice_xml,
                        naturaleza=naturaleza or "VENTA",  # Valor por defecto si no se especifica
                        metadata={
                            "asunto": msg_subject,
                            "remitente": msg_from,
                            "fecha_recepcion": msg_date,
                            "tipo_origen": "attached_document",
                            "message_id": message_id,
                            "attachment_index": attachment_index,
                            "document_type": "creditnote" if is_creditnote else "invoice",
                        },
                    )
                )
    else:
        # XML directo
        if is_ubl_invoice(xml_text):
            # Determinar si es CreditNote o Invoice
            xml_lower = xml_text.lower()
            is_creditnote = "<creditnote" in xml_lower or "<credit_note" in xml_lower

            invoice_xmls.append(
                InvoiceXMLDTO(
                    source_email_id=source_email_id,
                    source_filename=file.get("filename", source_filename),
                    xml_text=xml_text,
                    naturaleza=naturaleza or "VENTA",  # Valor por defecto si no se especifica
                    metadata={
                        "asunto": msg_subject,
                        "remitente": msg_from,
                        "fecha_recepcion": msg_date,
                        "tipo_origen": "direct_xml",
                            "message_id": message_id,
                            "attachment_index": attachment_index,
                        "document_type": "creditnote" if is_creditnote else "invoice",
                    },
                )
            )
