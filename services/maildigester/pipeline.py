"""
Pipeline principal de ingesta de facturas desde correo.

Orquesta el flujo completo: conexión → mensajes → adjuntos → descompresión →
detección UBL → retorno de XMLs listos para importar.

WARNING: FASE 1: Solo estructura y contratos, sin persistencia ni llamadas a ORM/DRF.
WARNING: SSoT: La persistencia real se hace en apps.facturas.services (Fase 2+).
WARNING: UID IMAP: Soporta procesamiento por UIDs para histórico completo + incremental.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from .archives import expand_archive, is_supported_archive
from .clasificador_pdf import clasificar_pdf
from .detectors import (
    extract_xml_from_attacheddocument,
    guess_file_kind,
    is_ubl_invoice,
    motivo_xml_sin_factura,
    tipo_documento_ubl,
)
from .exceptions import MailboxConnectionError
from .inbox_client import RealIMAPClient
from .registro import (
    INDICE_ERROR_CORREO,
    INDICE_PARTE_OMITIDA_BASE,
    Resultado,
    es_pdf,
    extension_de,
    registro_base,
    sha256_de,
)
from .schemas import InvoiceXMLDTO, MailboxConfigDTO

if TYPE_CHECKING:
    from .inbox_client import InboxClient

logger = logging.getLogger("maildigester")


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


def _contexto_mensaje(message: dict) -> dict:
    """Datos del correo que acompanan a cada registro de archivo."""
    em = message.get("_email_message")
    header = (
        (em.get("Message-ID") if em is not None else None) or message.get("message_id") or ""
    ).strip()
    try:
        uid = int(message.get("uid", message.get("id")))
    except TypeError, ValueError:
        uid = None
    return {
        "message_uid": uid,
        "message_id_header": header,
        "asunto": message.get("subject", ""),
        "remitente": message.get("from", ""),
        "fecha_recepcion": message.get("date", ""),
    }


def _emitir(on_attachment: Callable[[dict], None] | None, ctx: dict, **campos) -> None:
    if on_attachment:
        on_attachment(registro_base(ctx, **campos))


RESULTADO_PDF = {
    "FACTURA": Resultado.PDF_FACTURA,
    "NOTA_CREDITO": Resultado.PDF_FACTURA,
    "NOTA_DEBITO": Resultado.PDF_FACTURA,
    "OTRO": Resultado.PDF_OTRO,
    "ILEGIBLE": Resultado.PDF_ILEGIBLE,
}
MAX_PROFUNDIDAD_ZIP = 3  # adjunto ZIP (1) + hasta dos ZIP anidados


def _abrir_zip_anidado(
    file: dict,
    campos: dict,
    *,
    indice: int,
    ruta: str,
    ctx: dict,
    msg_id: str,
    source_filename: str,
    naturaleza: str | None,
    invoice_xmls: list[InvoiceXMLDTO],
    on_attachment: Callable[[dict], None] | None,
    profundidad: int,
) -> int:
    """Abre un ZIP que venia dentro de otro; sus miembros llevan la ruta `contenedor/miembro`."""
    omitidos: list[tuple[str, str]] = []
    try:
        miembros = expand_archive(file, omitidos)
    except Exception as exc:
        _emitir(
            on_attachment,
            ctx,
            outcome=Resultado.ARCHIVO_CORRUPTO,
            reason=str(exc)[:300],
            contenido=file.get("content") or b"",
            **campos,
        )
        return 0
    documentos = 0
    for miembro in miembros:
        sub = dict(miembro)
        sub_ruta = f"{ruta}/{miembro['filename']}"
        sub["filename"] = sub_ruta
        documentos += _procesar_hoja(
            sub,
            indice=indice,
            ruta=sub_ruta,
            ctx=ctx,
            msg_id=msg_id,
            source_filename=source_filename,
            naturaleza=naturaleza,
            invoice_xmls=invoice_xmls,
            on_attachment=on_attachment,
            profundidad=profundidad + 1,
        )
    for nombre, motivo in omitidos:
        _emitir(
            on_attachment,
            ctx,
            attachment_index=indice,
            member_path=f"{ruta}/{nombre}",
            filename=nombre.rsplit("/", 1)[-1],
            outcome=Resultado.MIEMBRO_OMITIDO,
            reason=motivo,
        )
    _emitir(
        on_attachment,
        ctx,
        outcome=Resultado.ARCHIVO_EXPANDIDO,
        documents_found=documentos,
        reason=f"zip anidado: {len(miembros)} archivos extraidos",
        contenido=file.get("content") or b"",
        **campos,
    )
    return documentos


def _procesar_hoja(
    file: dict,
    *,
    indice: int,
    ruta: str,
    ctx: dict,
    msg_id: str,
    source_filename: str,
    naturaleza: str | None,
    invoice_xmls: list[InvoiceXMLDTO],
    on_attachment: Callable[[dict], None] | None,
    profundidad: int = 1,
) -> int:
    """
    Un archivo que no es comprimido (adjunto directo o miembro de un ZIP): lo clasifica, extrae sus facturas si es XML
    y SIEMPRE deja su registro. Un ZIP dentro de un ZIP se abre hasta `MAX_PROFUNDIDAD_ZIP` niveles. Devuelve cuantas facturas / notas credito / notas debito extrajo.
    El registro lleva `contenido` (bytes) para que quien lo persiste pueda exportar el original a disco.
    """
    contenido = file.get("content") or b""
    nombre = file.get("filename", "")
    tipo = file.get("guessed_type")
    campos = {
        "attachment_index": indice,
        "member_path": ruta,
        "filename": nombre.rsplit("/", 1)[-1] if ruta else nombre,
        "content_type": file.get("content_type", ""),
        "size_bytes": len(contenido),
        "sha256": sha256_de(contenido),
    }

    if tipo == "xml":
        antes = len(invoice_xmls)
        _process_file_for_invoice(
            file,
            msg_id,
            source_filename,
            ctx["asunto"],
            ctx["remitente"],
            ctx["fecha_recepcion"],
            naturaleza,
            invoice_xmls,
            message_id=ctx["message_id_header"],
            attachment_index=indice,
            member_path=ruta,
        )
        extraidos = len(invoice_xmls) - antes
        if extraidos:
            _emitir(
                on_attachment,
                ctx,
                outcome=Resultado.UBL,
                documents_found=extraidos,
                reason=f"{extraidos} documento(s)",
                contenido=contenido,
                **campos,
            )
        elif not contenido.strip():
            _emitir(
                on_attachment, ctx, outcome=Resultado.XML_ILEGIBLE, reason="XML vacio", **campos
            )
        else:
            texto = contenido.decode("utf-8", errors="replace")
            _emitir(
                on_attachment,
                ctx,
                outcome=Resultado.XML_NO_FACTURA,
                reason=motivo_xml_sin_factura(texto),
                contenido=contenido,
                **campos,
            )
        return extraidos

    if (
        tipo == "zip"
        and profundidad < MAX_PROFUNDIDAD_ZIP
        and is_supported_archive(nombre, campos["content_type"])
    ):
        return _abrir_zip_anidado(
            file,
            campos,
            indice=indice,
            ruta=ruta,
            ctx=ctx,
            msg_id=msg_id,
            source_filename=source_filename,
            naturaleza=naturaleza,
            invoice_xmls=invoice_xmls,
            on_attachment=on_attachment,
            profundidad=profundidad,
        )
    if tipo in ("zip", "rar", "7z"):
        # Comprimido que no se abre (RAR/7z, o ZIP mas alla del tope de profundidad): queda registrado, no perdido.
        outcome = Resultado.ARCHIVO_ANIDADO if tipo == "zip" else Resultado.FORMATO_NO_SOPORTADO
        _emitir(
            on_attachment,
            ctx,
            outcome=outcome,
            reason=f"{tipo} dentro de un comprimido",
            contenido=contenido,
            **campos,
        )
    elif es_pdf(nombre, campos["content_type"], contenido):
        clase = clasificar_pdf(contenido)
        _emitir(
            on_attachment,
            ctx,
            outcome=RESULTADO_PDF[clase["tipo"]],
            reason=clase["motivo"],
            detected_type=clase["tipo"],
            detected_number=clase["numero"],
            detected_cufe=clase["cufe"],
            contenido=contenido,
            **campos,
        )
    else:
        _emitir(
            on_attachment,
            ctx,
            outcome=Resultado.IRRELEVANTE,
            reason=f"no es un formato de factura ({extension_de(nombre)})",
            **campos,
        )
    return 0


def _procesar_comprimido(
    attachment: dict,
    file_kind: str,
    *,
    indice: int,
    ctx: dict,
    msg_id: str,
    naturaleza: str | None,
    invoice_xmls: list[InvoiceXMLDTO],
    should_abort: Callable[[], bool] | None,
    on_event: Callable[[str, dict], None] | None,
    on_attachment: Callable[[dict], None] | None,
) -> None:
    filename = attachment["filename"]
    campos = {
        "attachment_index": indice,
        "filename": filename,
        "content_type": attachment["content_type"],
        "size_bytes": attachment["size_bytes"],
        "sha256": sha256_de(attachment["content"]),
    }
    omitidos: list[tuple[str, str]] = []
    try:
        miembros = expand_archive(
            {
                "filename": filename,
                "guessed_type": file_kind,
                "size_bytes": attachment["size_bytes"],
                "content": attachment["content"],
            },
            omitidos,
        )
    except Exception as exc:
        # MD-09: se reporta explicitamente en vez de perder el adjunto (RAR/7z sin libreria, ZIP corrupto).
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
        _emitir(
            on_attachment,
            ctx,
            outcome=(
                Resultado.FORMATO_NO_SOPORTADO
                if file_kind in ("rar", "7z")
                else Resultado.ARCHIVO_CORRUPTO
            ),
            reason=str(exc)[:300],
            contenido=attachment[
                "content"
            ],  # el original se exporta igual: se puede revisar a mano
            **campos,
        )
        return

    documentos = 0
    for miembro in miembros:
        if should_abort and should_abort():
            break
        documentos += _procesar_hoja(
            miembro,
            indice=indice,
            ruta=miembro["filename"],
            ctx=ctx,
            msg_id=msg_id,
            source_filename=filename,
            naturaleza=naturaleza,
            invoice_xmls=invoice_xmls,
            on_attachment=on_attachment,
        )
    for nombre, motivo in omitidos:
        _emitir(
            on_attachment,
            ctx,
            attachment_index=indice,
            member_path=nombre,
            filename=nombre.rsplit("/", 1)[-1],
            outcome=Resultado.MIEMBRO_OMITIDO,
            reason=motivo,
        )
    _emitir(
        on_attachment,
        ctx,
        outcome=Resultado.ARCHIVO_EXPANDIDO,
        documents_found=documentos,
        reason=f"{len(miembros)} archivos extraidos"
        + (f", {len(omitidos)} omitidos" if omitidos else ""),
        **campos,
    )


def _procesar_adjunto(
    attachment: dict,
    indice: int,
    *,
    config: MailboxConfigDTO,
    ctx: dict,
    msg_id: str,
    naturaleza: str | None,
    invoice_xmls: list[InvoiceXMLDTO],
    should_abort: Callable[[], bool] | None,
    on_event: Callable[[str, dict], None] | None,
    on_attachment: Callable[[dict], None] | None,
) -> None:
    filename = attachment["filename"]
    content = attachment["content"]
    content_type = attachment["content_type"]
    size_bytes = attachment["size_bytes"]
    campos = {
        "attachment_index": indice,
        "filename": filename,
        "content_type": content_type,
        "size_bytes": size_bytes,
        "sha256": sha256_de(content),
    }

    max_mb = config.get("max_attachment_mb", 50)
    if size_bytes > max_mb * 1024 * 1024:
        _emitir(
            on_attachment,
            ctx,
            outcome=Resultado.DEMASIADO_GRANDE,
            reason=f"{size_bytes / 1024 / 1024:.1f} MB excede el limite de {max_mb} MB",
            **campos,
        )
        return

    file_kind = guess_file_kind(filename, content_type, content)
    if file_kind in ("zip", "rar", "7z") and is_supported_archive(filename, content_type):
        _procesar_comprimido(
            attachment,
            file_kind,
            indice=indice,
            ctx=ctx,
            msg_id=msg_id,
            naturaleza=naturaleza,
            invoice_xmls=invoice_xmls,
            should_abort=should_abort,
            on_event=on_event,
            on_attachment=on_attachment,
        )
        return

    # Un "zip" que no es comprimido soportado (p. ej. .xlsx/.docx, que son ZIP por dentro) es un archivo comun.
    _procesar_hoja(
        {
            "filename": filename,
            "guessed_type": "xml" if file_kind == "xml" else "other",
            "content_type": content_type,
            "content": content,
        },
        indice=indice,
        ruta="",
        ctx=ctx,
        msg_id=msg_id,
        source_filename=filename,
        naturaleza=naturaleza,
        invoice_xmls=invoice_xmls,
        on_attachment=on_attachment,
    )


def _emitir_partes_omitidas(message: dict, ctx: dict, on_attachment) -> int:
    """Partes MIME que el cliente de buzon no pudo entregar como adjunto (sin nombre, vacias, ilegibles)."""
    omitidas = message.get("_partes_omitidas") or []
    for n, parte in enumerate(omitidas):
        _emitir(
            on_attachment,
            ctx,
            attachment_index=INDICE_PARTE_OMITIDA_BASE - n,
            filename=parte.get("filename", ""),
            content_type=parte.get("content_type", ""),
            size_bytes=parte.get("size_bytes", 0),
            outcome=Resultado.PARTE_OMITIDA,
            reason=parte.get("reason", ""),
        )
    return len(omitidas)


def _collect_from_messages(
    client: InboxClient,
    config: MailboxConfigDTO,
    messages: list[dict],
    naturaleza: str | None,
    should_abort: Callable[[], bool] | None = None,
    on_event: Callable[[str, dict], None] | None = None,
    on_attachment: Callable[[dict], None] | None = None,
) -> list[InvoiceXMLDTO]:
    """
    Logica compartida de procesamiento por mensaje: extraer adjuntos, expandir comprimidos, detectar XML UBL y
    finalizar (marcar leido/mover).

    Args:
        on_event: callback (evento, detalle) para comprimidos que no se pudieron abrir (MD-09).
        on_attachment: callback(registro) invocado UNA VEZ por cada archivo -adjunto o miembro de un comprimido- con
            su resultado (ver `registro.Resultado`). Es el registro por archivo de F1: ningun archivo se descarta sin
            que este callback lo vea. Tambien recibe `SIN_ADJUNTOS` (correo sin adjuntos) y `ERROR` (fallo del
            correo); un fallo en un adjunto ya no aborta los demas adjuntos del mismo correo.
    """
    invoice_xmls: list[InvoiceXMLDTO] = []

    for message in messages:
        # Verificar cancelación cooperativa
        if should_abort and should_abort():
            break

        msg_id = message.get("id", "unknown")
        ctx = _contexto_mensaje(message)

        try:
            attachments = client.get_attachments(message)
            omitidas = _emitir_partes_omitidas(message, ctx, on_attachment)

            if not attachments:
                if not omitidas:
                    _emitir(on_attachment, ctx, outcome=Resultado.SIN_ADJUNTOS)
                continue  # Mensaje sin adjuntos relevantes

            for attachment_index, attachment in enumerate(attachments):
                # Verificar cancelación cooperativa entre archivos
                if should_abort and should_abort():
                    break
                try:
                    _procesar_adjunto(
                        attachment,
                        attachment_index,
                        config=config,
                        ctx=ctx,
                        msg_id=msg_id,
                        naturaleza=naturaleza,
                        invoice_xmls=invoice_xmls,
                        should_abort=should_abort,
                        on_event=on_event,
                        on_attachment=on_attachment,
                    )
                except Exception as exc:
                    logger.warning(
                        "maildigester.adjunto_error",
                        exc_info=True,
                        extra={"message_uid": ctx["message_uid"], "adjunto": attachment_index},
                    )
                    _emitir(
                        on_attachment,
                        ctx,
                        attachment_index=attachment_index,
                        filename=attachment.get("filename", ""),
                        content_type=attachment.get("content_type", ""),
                        size_bytes=attachment.get("size_bytes", 0),
                        outcome=Resultado.ERROR,
                        reason=f"{type(exc).__name__}: {exc}"[:300],
                    )

            # 8) Finalizar mensaje (marcar como leído, mover, etc.)
            if config.get("mark_as_seen", False) or config.get("move_processed_to"):
                client.finalize(
                    message,
                    mark_as_seen=config.get("mark_as_seen", False),
                    move_to=config.get("move_processed_to"),
                )

        except Exception as exc:
            # Un correo que falla no detiene el lote, pero queda registrado (antes se perdia sin rastro).
            logger.warning(
                "maildigester.mensaje_error",
                exc_info=True,
                extra={"message_uid": ctx["message_uid"]},
            )
            _emitir(
                on_attachment,
                ctx,
                attachment_index=INDICE_ERROR_CORREO,
                outcome=Resultado.ERROR,
                reason=f"{type(exc).__name__}: {exc}"[:300],
            )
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
    from_contains: str | None = None,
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
        from_contains: texto que debe aparecer en el remitente o en el asunto (p. ej. "siigo"). None = sin filtro.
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
        filtro = {"from_contains": from_contains} if from_contains else {}
        return client.search_uids_by_date_range(date_from=date_from, date_to=date_to, **filtro)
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
    on_attachment: Callable[[dict], None] | None = None,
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
            on_attachment=on_attachment,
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
    on_attachment: Callable[[dict], None] | None = None,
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
                messages = [
                    m for m in client.fetch_messages(limit=len(uids)) if m.get("uid") == uid
                ]
            yield (
                uid,
                _collect_from_messages(
                    client,
                    config,
                    messages,
                    naturaleza,
                    should_abort=should_abort,
                    on_event=on_unsupported_archive,
                    on_attachment=on_attachment,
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
    member_path: str = "",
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
        # Procesar cada Invoice/CreditNote/DebitNote extraído del AttachedDocument
        for invoice_xml in attached_xmls:
            if is_ubl_invoice(invoice_xml):
                tipo_doc = tipo_documento_ubl(invoice_xml)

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
                            "member_path": member_path,
                            "document_type": tipo_doc,
                        },
                    )
                )
    else:
        # XML directo
        if is_ubl_invoice(xml_text):
            tipo_doc = tipo_documento_ubl(xml_text)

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
                        "member_path": member_path,
                        "document_type": tipo_doc,
                    },
                )
            )
