"""
Contrato de fila para listados DIAN (CSV/XLS/XLSX) (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN LOOP 2).

Un listado descargado desde el modulo "Historico" de la Solucion Gratuita
DIAN es un LISTADO/MANIFIESTO de documentos, no un sustituto del XML UBL.
Este modulo define el contrato de UNA fila de ese listado (DIANInvoiceListRow)
y la tabla de alias de columnas usada para mapear encabezados reales
(que varian en idioma/capitalizacion/orden) a los campos del contrato.

Los campos que no existan en el archivo quedan en None -- nunca se inventan
(PLAN LOOP 2, "Los campos que no existan en el archivo deben quedar None;
nunca inventarlos").
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

# Campos del contrato DIANInvoiceListRow (PLAN LOOP 2). El orden no importa
# para el mapeo, solo documenta el contrato esperado.
ROW_FIELDS = (
    "document_type",
    "document_number",
    "prefix",
    "issue_date",
    "emitter_nit",
    "emitter_name",
    "receiver_nit",
    "receiver_name",
    "total",
    "iva",
    "status",
    "events",
    "cufe",
    "cude",
)

# Tabla de alias: columna_normalizada -> campo del contrato.
# Las claves ya estan normalizadas con _normalize_header() (minusculas, sin
# acentos, separador "_") para que el lookup sea un dict directo, no fuzzy
# matching -- el listado DIAN tiene columnas bien definidas por la propia
# plataforma, a diferencia de un catalogo de productos de un proveedor
# cualquiera (ver SemanticMapper en normalizers.py, deliberadamente NO
# reutilizado aqui: sus sinonimos son especificos de Producto).
COLUMN_ALIASES: dict[str, str] = {
    # document_type
    "tipo_de_documento": "document_type",
    "tipo_documento": "document_type",
    "document_type": "document_type",
    "tipo": "document_type",
    # document_number / prefix
    "numero_factura": "document_number",
    "num_factura_venta": "document_number",
    "numero_de_documento": "document_number",
    "numero_documento": "document_number",
    "serie_correlativo": "document_number",
    "numero": "document_number",
    "consecutivo": "document_number",
    "folio": "document_number",
    "prefijo_numero": "document_number",
    "prefijo": "prefix",
    "prefix": "prefix",
    # issue_date
    "fecha_emision": "issue_date",
    "fecha_de_emision": "issue_date",
    "fecha_expedicion": "issue_date",
    "issue_date": "issue_date",
    "fecha": "issue_date",
    # emitter
    "nit_emisor": "emitter_nit",
    "nit_del_emisor": "emitter_nit",
    "identificacion_emisor": "emitter_nit",
    "emisor_nit": "emitter_nit",
    "identificacion_emisor_factura": "emitter_nit",
    "nombre_emisor_factura": "emitter_name",
    "emisor": "emitter_name",
    "nombre_emisor": "emitter_name",
    "razon_social_emisor": "emitter_name",
    "nombre_del_emisor": "emitter_name",
    # receiver
    "nit_receptor": "receiver_nit",
    "nit_del_receptor": "receiver_nit",
    "identificacion_receptor": "receiver_nit",
    "identificacion_adquiriente": "receiver_nit",
    "receptor_nit": "receiver_nit",
    "receptor": "receiver_name",
    "nombre_receptor": "receiver_name",
    "razon_social_receptor": "receiver_name",
    "adquiriente": "receiver_name",
    "nombre_adquiriente": "receiver_name",
    # total
    "importe_total": "total",
    "valor_facturado": "total",
    "valor_total": "total",
    "total_factura": "total",
    "total": "total",
    "monto_total": "total",
    # iva -- el reporte oficial "Documentos recibidos/enviados" trae el IVA por
    # documento. Los listados mas pobres no lo traen (queda None). Ver AUDITORIA_
    # CONTABILIDAD_DIAN_2026.md: sirve para capturar el IVA descontable de compras
    # sin XML.
    "iva": "iva",
    "iva_total": "iva",
    "total_iva": "iva",
    "valor_iva": "iva",
    # status / events
    "estado": "status",
    "status": "status",
    "estado_documento": "status",
    "eventos": "events",
    "evento": "events",
    "events": "events",
    "eventos_dian": "events",
    # cufe / cude
    "cufe": "cufe",
    "cufe_codigo_unico_de_factura_electronica": "cufe",
    "codigo_unico_de_facturacion_electronica": "cufe",
    "cude": "cude",
    "codigo_unico_de_documento_electronico": "cude",
    # Reporte oficial "Documentos recibidos/enviados" de la DIAN: una sola columna
    # combinada "CUFE/CUDE" (normalize_header -> "cufe_cude"). Se mapea a cufe por
    # defecto; normalize_row la rutea a cude cuando el documento es una nota credito.
    "cufe_cude": "cufe",
    "cufe_o_cude": "cufe",
}

# Formatos de fecha a probar, en orden. El listado DIAN tipicamente usa
# dd/mm/yyyy, pero se admite ISO y variantes con hora para robustez.
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)


def normalize_header(raw: Any) -> str:
    """
    Normaliza un encabezado de columna para hacer lookup en COLUMN_ALIASES.

    minusculas, sin acentos, espacios/puntos -> "_", sin caracteres especiales.
    """
    text = str(raw if raw is not None else "").strip().lower()
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^\w\s]", "_", text)
    text = re.sub(r"\s+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text


def build_column_mapping(headers: list[Any]) -> dict[str, str]:
    """
    Mapea encabezados reales del archivo a campos del contrato.

    Returns:
        dict {header_original: campo_contrato} -- solo headers con match.
    """
    mapping: dict[str, str] = {}
    used_fields: set[str] = set()
    for header in headers:
        normalized = normalize_header(header)
        field = COLUMN_ALIASES.get(normalized)
        if field and field not in used_fields:
            mapping[str(header)] = field
            used_fields.add(field)
    return mapping


def _clean_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "null", "na"):
        return None
    return text


def parse_dian_date(value: Any) -> date | None:
    """Parsea una fecha del listado DIAN probando varios formatos conocidos."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _clean_or_none(value)
    if not text:
        return None
    # Algunos exports traen hora pegada sin separador claro; nos quedamos
    # con la parte de fecha si viene con espacio.
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_dian_amount(value: Any) -> Decimal | None:
    """
    Convierte un importe del listado DIAN a Decimal de forma segura.

    Reutiliza la misma heuristica coma/punto que
    normalize_numeric_to_decimal_string (normalizers.py), pero retorna
    Decimal|None (None si no hay valor, nunca inventa 0 como si fuera el
    importe real).
    """
    text = _clean_or_none(value)
    if text is None:
        if isinstance(value, (int, float, Decimal)):
            try:
                return Decimal(str(value))
            except InvalidOperation:
                return None
        return None

    text = text.replace("$", "").replace(" ", "")
    tiene_coma = "," in text
    tiene_punto = "." in text

    if tiene_coma and tiene_punto:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif tiene_coma:
        pos = text.rfind(",")
        if len(text) - pos - 1 in (1, 2):
            text = text.replace(",", ".")
        else:
            text = text.replace(",", "")
    elif tiene_punto:
        pos = text.rfind(".")
        if len(text) - pos - 1 not in (1, 2):
            text = text.replace(".", "")

    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def json_safe_value(value: Any) -> Any:
    """
    Convierte un valor a algo serializable por JSONField (Postgres JSON):
    date/datetime -> ISO string, Decimal -> str, float NaN -> None, listas
    recursivamente. Usado en la frontera de persistencia (raw_data/
    normalized_data) -- la logica de matching sigue trabajando con
    date/Decimal reales ANTES de llegar a esta frontera.
    """
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float) and value != value:  # NaN
        return None
    if isinstance(value, list):
        return [json_safe_value(v) for v in value]
    if isinstance(value, dict):
        return {k: json_safe_value(v) for k, v in value.items()}
    return value


def serialize_row_for_storage(row: dict[str, Any]) -> dict[str, Any]:
    """Aplica json_safe_value() a todos los campos de una fila (raw o normalizada)."""
    return {k: json_safe_value(v) for k, v in row.items()}


def _es_nota_credito(document_type: str | None) -> bool:
    """True si el 'Tipo de documento' del listado DIAN es una nota credito.

    Reconoce las variantes del reporte oficial ("Nota de credito electronica",
    "Nota Credito", "Credit Note", ...). Una nota debito NO es nota credito.
    """
    if not document_type:
        return False
    t = normalize_header(document_type)
    return ("nota" in t and "credito" in t) or "credit_note" in t


def normalize_row(
    raw_row: dict[str, Any], column_mapping: dict[str, str], row_number: int
) -> dict[str, Any]:
    """
    Convierte una fila cruda (dict columna_original -> valor) en un
    DIANInvoiceListRow normalizado segun column_mapping.

    Args:
        raw_row: fila como vino del archivo (claves = encabezados originales).
        column_mapping: {header_original: campo_contrato} (ver build_column_mapping).
        row_number: numero de fila (1-indexado, excluyendo encabezado) -- para
            trazabilidad (source_row_number).

    Returns:
        dict DIANInvoiceListRow -- campos ausentes quedan en None.
    """
    by_field: dict[str, Any] = {}
    for header, field in column_mapping.items():
        if header in raw_row:
            by_field[field] = raw_row[header]

    document_number = _clean_or_none(by_field.get("document_number"))
    prefix = _clean_or_none(by_field.get("prefix"))
    # Si el numero vino con prefijo pegado (ej. "SETT930045") y no hay
    # columna de prefijo separada, se deja tal cual -- no se adivina donde
    # termina el prefijo y empieza el consecutivo (evita inventar datos).

    events_raw = by_field.get("events")
    if events_raw is None:
        events: list[str] | None = None
    else:
        events_text = _clean_or_none(events_raw)
        events = None
        if events_text:
            # Eventos suelen venir separados por "," ";" o "|" en un solo campo.
            parts = re.split(r"[;,|]", events_text)
            events = [p.strip() for p in parts if p.strip()]

    document_type = _clean_or_none(by_field.get("document_type"))
    cufe = _clean_or_none(by_field.get("cufe"))
    cude = _clean_or_none(by_field.get("cude"))
    # El reporte oficial "Documentos recibidos/enviados" de la DIAN trae una sola
    # columna "CUFE/CUDE" (mapeada a cufe). Para una nota credito ese codigo es el
    # CUDE: se concilia contra NotaCredito.cude, no contra Factura.cufe. Se rutea
    # solo si el codigo entro por la columna combinada y no vino un CUDE propio.
    if cufe and not cude and _es_nota_credito(document_type):
        cufe, cude = None, cufe

    return {
        "document_type": document_type,
        "document_number": document_number,
        "prefix": prefix,
        "issue_date": parse_dian_date(by_field.get("issue_date")),
        "emitter_nit": _clean_or_none(by_field.get("emitter_nit")),
        "emitter_name": _clean_or_none(by_field.get("emitter_name")),
        "receiver_nit": _clean_or_none(by_field.get("receiver_nit")),
        "receiver_name": _clean_or_none(by_field.get("receiver_name")),
        "total": parse_dian_amount(by_field.get("total")),
        "iva": parse_dian_amount(by_field.get("iva")),
        "status": _clean_or_none(by_field.get("status")),
        "events": events,
        "cufe": cufe,
        "cude": cude,
        "source_row_number": row_number,
    }
