"""
Parser UBL 2.1 para importación de facturas electrónicas DIAN.

# WARNING: v2.30: Service Layer Pattern - Separado de services.py para mantener SRP.
Este módulo solo mapea UBL→DTO; el parsing de bytes se hace en xml_parser.

# WARNING: CONSUME: apps/services/xml_parser para helpers genéricos (xpath, text, attr).
# WARNING: NO PARSEA BYTES: Acepta root ya parseado (etree._Element).

# WARNING: SEGURIDAD: Parser robusto con namespaces dinámicos y local-name() para evitar
fallos por prefijos no declarados (ej. sts:).

# WARNING: SOPORTE AttachedDocument: Si el root es AttachedDocument, extrae el Invoice
interno desde CDATA en //cac:Attachment//cbc:Description.

DEF-002 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): este modulo
tenia dos funciones mas, `importar_factura_desde_ubl()` y `parse_ubl_to_dict()` --
un segundo parser UBL completo, fallback de `FacturaBusinessService` cuando
`FEATURE_DOCUMENT_PIPELINE`/`HAS_DOCUMENT_INGEST` estaban apagados. Se retiraron:
dormidos en los 3 entornos reales (dev/test/Docker, el flag nunca tiene override a
False), 0/40 equivalentes al parser primario (`services/document_parser/`) incluso
despues de corregir su crash (DEF-001), sin ningun test que dependiera de su
correccion, y `importar_factura_desde_ubl()` ya no tenia ningun caller real. Los
helpers de este archivo (usados por `fast_get_cufe`/`_parse_xml`/
`_extraer_invoice_desde_attached_document`, que SI siguen en uso real) se
conservaron intactos.
"""

import logging
import re
from datetime import date, datetime, time
from decimal import Decimal

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from lxml import etree

from services.document_parser.xml_parser.core import xpath

logger = logging.getLogger(__name__)

# [S3] Tope de bytes ANTES de parsear: huge_tree=True quita los limites de libxml2, asi que
# sin esto un adjunto de correo (hasta 50 MB) se cargaria entero en memoria. Es mayor que el
# limite de subida HTTP (20 MB) y que cualquier UBL real con PDF embebido.
MAX_UBL_BYTES = 25 * 1024 * 1024


def _validar_tamano_ubl(size_bytes: int) -> None:
    if size_bytes > MAX_UBL_BYTES:
        raise ValueError(
            f"El XML pesa {size_bytes / 1024 / 1024:.1f} MB y supera el maximo permitido "
            f"de {MAX_UBL_BYTES // 1024 // 1024} MB."
        )


# --- Pre-validación de Idempotencia (Vía Rápida) ---


def fast_get_cufe(xml_bytes: bytes) -> str | None:
    """
    # WARNING: v2.61.2: Pre-validación de Idempotencia - Extrae CUFE/CUDE usando regex rápida.

    Busca el CUFE/CUDE en el XML usando búsqueda de texto plano (regex) antes del parsing completo.
    Esto permite verificar idempotencia sin cargar todo el XML en memoria, ejecutándose en los primeros milisegundos.

    Busca el contenido dentro de las etiquetas <cbc:UUID> o variantes con namespaces.

    Args:
        xml_bytes: Bytes del XML a analizar

    Returns:
        CUFE/CUDE encontrado o None si no se encuentra

    Example:
        >>> xml = b'<Invoice><cbc:UUID>ABC123...</cbc:UUID></Invoice>'
        >>> fast_get_cufe(xml)
        'ABC123...'
    """
    if not xml_bytes:
        return None

    # Convertir a string si es necesario (solo para búsqueda, no parsing completo)
    try:
        xml_str = (
            xml_bytes.decode("utf-8", errors="ignore")
            if isinstance(xml_bytes, bytes)
            else str(xml_bytes)
        )
    except Exception as e:
        logger.debug(f"[fast_get_cufe] Error decodificando XML: {e}")
        return None

    # # WARNING: v2.61.2: Regex para buscar CUFE/CUDE en el XML
    # Busca patrones como: <cbc:UUID>CUFE_AQUI</cbc:UUID> o <UUID>CUFE_AQUI</UUID>
    # También busca con local-name() y namespaces variados
    # Prioridad: buscar primero <cbc:UUID> (más común en UBL 2.1)
    patterns = [
        # Patrón más específico: <cbc:UUID> o <cac:UUID> con cualquier atributo
        r"<[^>]*:UUID[^>]*>([A-Za-z0-9\-]{20,})</[^>]*:UUID[^>]*>",
        # Patrón genérico: <UUID> sin namespace
        r"<UUID[^>]*>([A-Za-z0-9\-]{20,})</UUID>",
        # Patrón flexible: cualquier etiqueta que contenga UUID
        r"<[^>]*UUID[^>]*>([A-Za-z0-9\-]{20,})</[^>]*>",
        # Patrón para CDATA o contenido con UUID
        r"UUID[^>]*>([A-Za-z0-9\-]{50,})<",
    ]

    for pattern in patterns:
        match = re.search(pattern, xml_str, re.IGNORECASE | re.DOTALL)
        if match:
            cufe_cude = match.group(1).strip()
            # Validar que tenga formato razonable (al menos 20 caracteres alfanuméricos)
            # Los CUFE/CUDE típicamente tienen 50+ caracteres, pero aceptamos desde 20
            if len(cufe_cude) >= 20 and re.match(r"^[A-Za-z0-9\-]+$", cufe_cude):
                logger.debug(f"[fast_get_cufe] CUFE encontrado: {cufe_cude[:20]}...")
                return cufe_cude

    logger.debug("[fast_get_cufe] No se encontró CUFE/CUDE en el XML")
    return None


# --- Utilidades de parsing seguras (mantenidas para compatibilidad interna) ---


def _parse_xml(xml_input: str | bytes) -> etree._Element:
    """
    Parser robusto: acepta bytes o str, detecta encoding desde declaración XML.

    # WARNING: FORÉNSICA: Respeta encoding declarado en XML (<?xml version="1.0" encoding="...">).
    Si es str, lo convierte a bytes asumiendo UTF-8; si es bytes, lxml detecta encoding.

    # WARNING: NOTA: Para archivos grandes (>2MB) con AttachedDocument, el parsing optimizado se hace
    en _extraer_invoice_desde_attached_document usando iterparse. Esta función se usa para
    el parsing inicial del root, que es necesario para detectar el tipo de documento.

    Args:
        xml_input: XML como string o bytes

    Returns:
        Elemento raíz del XML parseado
    """
    parser = etree.XMLParser(
        ns_clean=True,
        remove_blank_text=True,
        recover=True,
        huge_tree=True,  # Soporta XML grandes
        # WARNING: [SEC-A3] resolve_entities=False bloquea expansion de entidades
        # (XXE / "billion laughs"). huge_tree=True desactiva los limites de tamano
        # de libxml2, pero sin resolucion de entidades no hay vector de expansion
        # que explotar -- sigue soportando facturas UBL legitimas grandes.
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
    )
    if isinstance(xml_input, bytes):
        _validar_tamano_ubl(len(xml_input))
        # lxml detecta encoding desde declaración XML automáticamente
        root = etree.fromstring(xml_input, parser=parser)
    else:
        # Si es str, convertir a bytes asumiendo UTF-8 (fallback)
        xml_bytes = xml_input.encode("utf-8", errors="ignore")
        _validar_tamano_ubl(len(xml_bytes))
        root = etree.fromstring(xml_bytes, parser=parser)
    return root


def _ns(root: etree._Element) -> dict:
    """
    Mapa de namespaces dinámico desde el documento + fallbacks UBL comunes.
    Evita fallos por prefijos no pasados al XPath.
    """
    ns = {k: v for k, v in (root.nsmap or {}).items() if k}  # ignora None (default NS)
    # Fallbacks UBL (no pisan los del documento)
    ns.setdefault("cbc", "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2")
    ns.setdefault("cac", "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2")
    ns.setdefault("ext", "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2")
    # No hardcodear 'sts'; si el XML lo aporta, vendrá en root.nsmap; si no, evita usarlo en XPath.
    return ns


def _x(root: etree._Element, expr: str):
    """
    Helper de XPath que siempre inyecta el nsmap del documento.

    # WARNING: DEPRECATED: Usar apps.services.xml_parser.xpath() en su lugar.
    Mantenido para compatibilidad con código existente.

    Raises:
        ValueError: Si hay error de evaluación XPath (mapeado desde etree.XPathEvalError)
    """
    try:
        return root.xpath(expr, namespaces=_ns(root))
    except etree.XPathEvalError as e:
        raise ValueError(f"XPath no válido o namespaces inesperados: {e}") from e


def _aware_issue_datetime(issue_date: str | None, issue_time: str | None) -> datetime | None:
    """
    Parsea fecha/hora de emisión con manejo timezone-aware.

    # WARNING: TIMEZONE-AWARE: Retorna datetime con timezone si está disponible.
    # WARNING: VALIDATION: Lanza ValueError genérica si la fecha no es válida (el ViewSet la convertirá a 400 minimal).

    Args:
        issue_date: String de fecha (ej: "2024-01-15")
        issue_time: String de hora opcional (ej: "14:30:00")

    Returns:
        Objeto datetime timezone-aware

    Raises:
        ValueError: Si la fecha/hora no es válida (mensaje genérico)
    """
    if not issue_date and not issue_time:
        return None

    s = issue_date or ""
    if issue_time:
        s = f"{s}T{issue_time}" if "T" not in s else s

    dt = parse_datetime(s)

    # Fallback: formatos manuales si parse_datetime falla
    if dt is None:
        formatos = [
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
        ]
        for formato in formatos:
            try:
                dt = datetime.strptime(s, formato)
                break
            except ValueError:
                continue

    if dt is None:
        # ValueError genérica; el ViewSet la convertirá a 400 minimal
        raise ValueError("issue_datetime_invalid")

    # Asegurar timezone-aware
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())

    return dt


def parsear_fecha_dian(fecha_str: str, hora_str: str | None = None) -> datetime | None:
    """
    Parsea una fecha en formato DIAN con manejo de timezone.

    # WARNING: DEPRECATED: Usar _aware_issue_datetime() para mejor manejo de errores.
    Mantenido por compatibilidad.

    Args:
        fecha_str: String de fecha en formato DIAN (ej: "2024-01-15")
        hora_str: String de hora opcional (ej: "14:30:00")

    Returns:
        Objeto datetime timezone-aware o None si no se puede parsear
    """
    try:
        return _aware_issue_datetime(fecha_str, hora_str)
    except ValueError:
        return None


def parsear_fecha_simple(fecha_str: str) -> date | None:
    """Parsea una fecha simple (sin hora)."""
    try:
        return datetime.strptime(fecha_str, "%Y-%m-%d").date()
    except ValueError:
        return None


def parsear_hora(hora_str: str) -> time | None:
    """Parsea una hora."""
    try:
        return datetime.strptime(hora_str, "%H:%M:%S").time()
    except ValueError:
        return None


def extraer_texto(
    elemento: etree._Element, ruta: str, namespaces: dict = None, default: str = ""
) -> str:
    """
    Extrae texto de un elemento XML usando una ruta XPath simple (sin predicados/local-name()).

    # WARNING: LIMITACIÓN: .find() no soporta XPath completo. Para rutas con predicados, local-name(),
    o /text(), usa extraer_texto_xpath().

    Args:
        elemento: Elemento raíz o elemento padre
        ruta: Ruta XPath relativa simple (sin predicados)
        namespaces: Diccionario de namespaces (opcional, si no se proporciona usa _ns())
        default: Valor por defecto si no se encuentra

    Returns:
        Texto del elemento o default
    """
    if namespaces is None:
        namespaces = _ns(elemento)
    resultado = elemento.find(ruta, namespaces) if namespaces else elemento.find(ruta)
    if resultado is not None and resultado.text:
        return resultado.text.strip()
    return default


def extraer_texto_xpath(
    elemento: etree._Element, expr: str, namespaces: dict = None, default: str = ""
) -> str:
    """
    Extrae texto usando XPath completo (soporta local-name(), //, text(), predicados).

    # WARNING: FORÉNSICA: Usa .xpath() en lugar de .find() para soportar XPath completo.

    Args:
        elemento: Elemento raíz o elemento padre
        expr: Expresión XPath completa (puede incluir local-name(), predicados, /text())
        namespaces: Diccionario de namespaces (opcional, si no se proporciona usa _ns())
        default: Valor por defecto si no se encuentra

    Returns:
        Texto del elemento o default
    """
    if namespaces is None:
        namespaces = _ns(elemento)
    try:
        nodos = elemento.xpath(expr, namespaces=namespaces)
        if not nodos:
            return default
        v = nodos[0]
        if isinstance(v, str):
            return v.strip()
        if hasattr(v, "text") and v.text:
            return v.text.strip()
        return default
    except etree.XPathEvalError:
        return default


def extraer_decimal(
    elemento: etree._Element, ruta: str, namespaces: dict = None, default: Decimal = Decimal("0.00")
) -> Decimal:
    """
    Extrae un valor decimal de un elemento XML usando ruta simple.

    # WARNING: LIMITACIÓN: .find() no soporta XPath completo. Para rutas con predicados, usa extraer_decimal_xpath().

    Args:
        elemento: Elemento raíz o elemento padre
        ruta: Ruta XPath relativa simple (sin predicados)
        namespaces: Diccionario de namespaces (opcional, si no se proporciona usa _ns())
        default: Valor por defecto si no se encuentra

    Returns:
        Decimal o default
    """
    if namespaces is None:
        namespaces = _ns(elemento)
    resultado = elemento.find(ruta, namespaces) if namespaces else elemento.find(ruta)
    if resultado is not None and resultado.text:
        try:
            return Decimal(resultado.text.strip())
        except ValueError, TypeError:
            pass
    return default


def extraer_decimal_xpath(
    elemento: etree._Element, expr: str, namespaces: dict = None, default: Decimal = Decimal("0.00")
) -> Decimal:
    """
    Extrae un valor decimal usando XPath completo (soporta local-name(), //, predicados).

    # WARNING: FORÉNSICA: Usa .xpath() en lugar de .find() para soportar XPath completo.

    Args:
        elemento: Elemento raíz o elemento padre
        expr: Expresión XPath completa
        namespaces: Diccionario de namespaces (opcional, si no se proporciona usa _ns())
        default: Valor por defecto si no se encuentra

    Returns:
        Decimal o default
    """
    texto = extraer_texto_xpath(elemento, expr, namespaces, "")
    if not texto:
        return default
    try:
        return Decimal(texto)
    except ValueError, TypeError:
        return default


def extraer_entero(
    elemento: etree._Element, ruta: str, namespaces: dict = None, default: int = 0
) -> int:
    """
    Extrae un valor entero de un elemento XML usando ruta simple.

    # WARNING: LIMITACIÓN: .find() no soporta XPath completo. Para rutas con predicados, usa extraer_entero_xpath().
    """
    if namespaces is None:
        namespaces = _ns(elemento)
    resultado = elemento.find(ruta, namespaces) if namespaces else elemento.find(ruta)
    if resultado is not None and resultado.text:
        try:
            return int(resultado.text.strip())
        except ValueError, TypeError:
            pass
    return default


def extraer_entero_xpath(
    elemento: etree._Element, expr: str, namespaces: dict = None, default: int = 0
) -> int:
    """
    Extrae un valor entero usando XPath completo (soporta local-name(), //, predicados).

    # WARNING: FORÉNSICA: Usa .xpath() en lugar de .find() para soportar XPath completo.
    """
    texto = extraer_texto_xpath(elemento, expr, namespaces, "")
    if not texto:
        return default
    try:
        return int(texto)
    except ValueError, TypeError:
        return default


def _limpiar_cdata_eficiente(texto: str) -> str:
    """
    # WARNING: v2.61.2: Limpia marcadores CDATA de forma eficiente usando regex y buffer de memoria.

    Usa regex para limpiar CDATA markers de forma más eficiente que reemplazo manual de strings.
    Optimizado para manejar grandes bloques de texto sin cargar todo en memoria.

    Args:
        texto: Texto que puede contener marcadores CDATA

    Returns:
        Texto sin marcadores CDATA
    """
    if not texto:
        return texto

    # # WARNING: v2.61.2: Regex optimizado para limpiar CDATA - más eficiente que reemplazo manual
    # Patrón: <![CDATA[contenido]]> → contenido
    # Usa non-greedy matching (.*?) para evitar capturar múltiples bloques CDATA
    texto_limpio = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", texto, flags=re.DOTALL)

    return texto_limpio


def _extraer_invoice_desde_attached_document(
    root: etree._Element, xml_bytes: bytes | None = None
) -> etree._Element | None:
    """
    Si root es AttachedDocument, extrae el Invoice interno desde CDATA o ExternalReference.

    # WARNING: v2.61.2: OPTIMIZACIÓN - Usa iterparse para archivos grandes (>2MB) para evitar cargar todo en memoria.
    # WARNING: FORÉNSICA: Busca Invoice en múltiples ubicaciones:
    - //cac:Attachment//cbc:Description (CDATA)
    - //cac:Attachment//cac:ExternalReference//cbc:Description (texto)

    # WARNING: LIMPIEZA CDATA: Usa función optimizada _limpiar_cdata_eficiente() con buffer de memoria.

    Args:
        root: Elemento raíz del XML (ya parseado)
        xml_bytes: Bytes originales del XML (opcional, para usar iterparse si es grande)

    Returns:
        Elemento Invoice/CreditNote interno o None si no se encuentra

    Raises:
        ValueError: Si es AttachedDocument pero no se encuentra Invoice/CreditNote embebido
    """
    from io import BytesIO

    from lxml.etree import QName

    local = QName(root).localname.lower()

    _SUPPORTED_DOC_TYPES = {"invoice", "creditnote", "debitnote"}

    if local in _SUPPORTED_DOC_TYPES:
        return root

    if local == "attacheddocument":
        # # WARNING: v2.61.2: OPTIMIZACIÓN - Usar iterparse para archivos grandes (>2MB)
        # Si tenemos xml_bytes y es grande, usar iterparse para evitar cargar todo en memoria
        use_iterparse = xml_bytes and len(xml_bytes) > 2_000_000  # 2MB

        if use_iterparse:
            _validar_tamano_ubl(len(xml_bytes))
            # Usar iterparse para archivos grandes - procesamiento por chunks
            try:
                parser = etree.XMLParser(
                    ns_clean=True,
                    remove_blank_text=True,
                    recover=True,
                    huge_tree=True,
                    # WARNING: [SEC-A3] ver nota en _parse_xml() -- mismo hardening XXE.
                    resolve_entities=False,
                    load_dtd=False,
                    no_network=True,
                )
                context = etree.iterparse(BytesIO(xml_bytes), events=("end",), parser=parser)

                invoice_xml_content = None
                buffer_size = 0
                max_buffer_size = 10_000_000  # 10MB máximo para el buffer

                for _event, elem in context:
                    # Buscar Description que contenga Invoice/CreditNote/DebitNote
                    if elem.tag and "Description" in elem.tag and elem.text:
                        text_content = elem.text.strip()
                        buffer_size += len(text_content)

                        # # WARNING: v2.61.2: Limpiar CDATA con función optimizada (buffer de memoria)
                        text_content = _limpiar_cdata_eficiente(text_content)

                        # Verificar si contiene Invoice/CreditNote/DebitNote
                        if text_content and any(
                            tag in text_content
                            for tag in (
                                "<Invoice",
                                "<invoice",
                                "<CreditNote",
                                "<creditnote",
                                "<DebitNote",
                                "<debitnote",
                            )
                        ):
                            invoice_xml_content = text_content
                            break

                        # Protección: evitar buffer excesivo
                        if buffer_size > max_buffer_size:
                            logger.warning(
                                f"[_extraer_invoice_desde_attached_document] Buffer excedido ({buffer_size} bytes), deteniendo búsqueda"
                            )
                            break

                    # # WARNING: v2.61.2: Limpiar elementos procesados para liberar memoria inmediatamente
                    elem.clear()
                    while elem.getprevious() is not None:
                        del elem.getparent()[0]

                if invoice_xml_content:
                    try:
                        invoice_root = _parse_xml(
                            invoice_xml_content.encode("utf-8", errors="ignore")
                            if isinstance(invoice_xml_content, str)
                            else invoice_xml_content
                        )
                        if QName(invoice_root).localname.lower() in _SUPPORTED_DOC_TYPES:
                            logger.debug(
                                f"[_extraer_invoice_desde_attached_document] Documento extraído exitosamente usando iterparse (tamaño: {len(invoice_xml_content)})"
                            )
                            return invoice_root
                    except Exception as e:
                        logger.warning(
                            f"[_extraer_invoice_desde_attached_document] Error parseando documento extraído: {e}"
                        )
            except Exception as e:
                # Si iterparse falla, continuar con método normal
                logger.warning(
                    f"[_extraer_invoice_desde_attached_document] Error con iterparse, usando método normal: {e}"
                )

        # Método normal (para archivos pequeños o fallback)
        # Buscar en múltiples ubicaciones
        # 1. //cac:Attachment//cbc:Description (CDATA o texto)
        attachment_nodes = xpath(root, "//*[local-name()='Attachment']")
        for attachment in attachment_nodes:
            # Buscar Description directamente
            description_nodes = xpath(attachment, ".//*[local-name()='Description']")
            for desc in description_nodes:
                if desc.text:
                    invoice_xml = desc.text.strip()
                    invoice_xml = _limpiar_cdata_eficiente(invoice_xml)
                    if invoice_xml:
                        try:
                            invoice_root = _parse_xml(
                                invoice_xml.encode("utf-8", errors="ignore")
                                if isinstance(invoice_xml, str)
                                else invoice_xml
                            )
                            if QName(invoice_root).localname.lower() in _SUPPORTED_DOC_TYPES:
                                return invoice_root
                        except Exception:
                            continue

            # 2. //cac:ExternalReference//cbc:Description (alternativa)
            external_ref_nodes = xpath(attachment, ".//*[local-name()='ExternalReference']")
            for ext_ref in external_ref_nodes:
                desc_nodes = xpath(ext_ref, ".//*[local-name()='Description']")
                for desc in desc_nodes:
                    if desc.text:
                        invoice_xml = desc.text.strip()
                        invoice_xml = _limpiar_cdata_eficiente(invoice_xml)
                        if invoice_xml:
                            try:
                                invoice_root = _parse_xml(
                                    invoice_xml.encode("utf-8", errors="ignore")
                                    if isinstance(invoice_xml, str)
                                    else invoice_xml
                                )
                                if QName(invoice_root).localname.lower() in _SUPPORTED_DOC_TYPES:
                                    return invoice_root
                            except Exception:
                                continue

        # Si llegamos aquí, es AttachedDocument pero no se encontró documento soportado
        raise ValueError(
            "AttachedDocument: no se encontró Invoice/CreditNote/DebitNote embebido en cbc:Description"
        )

    # Si no es Invoice/CreditNote/DebitNote ni AttachedDocument, retornar None (el caller manejará)
    return None
