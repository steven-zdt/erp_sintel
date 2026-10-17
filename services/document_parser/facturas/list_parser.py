"""
Parser tabular de listados DIAN para Facturas (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN LOOP 3).

Transforma un archivo CSV/XLS/XLSX de listado DIAN (modulo "Historico",
documentos enviados/recibidos) en N filas DIANInvoiceListRow (ver
dian_list_contract.py), UNA por cada fila real del archivo -- a diferencia
de services/document_parser/csv_parser/ y excel_parser/ (genericos,
de un solo DTO por archivo) y de facturas/excel_parser.py (idem, un solo
DTO), este parser es especifico de dominio para listados y SIEMPRE produce
una lista.

No depende de document_ingest/router.py ni de normalizers.normalize_content()
-- ese pipeline esta diseñado para "1 archivo = 1 documento = 1 DTO" (ver
PLAN LOOP 1, H2/H4) y mezclar ambos modelos seria la causa raiz del bug que
esta mision corrige. Este modulo es deliberadamente independiente.
"""

from __future__ import annotations

import csv
import io
import logging
from typing import Any

from services.document_parser.facturas.dian_list_contract import (
    build_column_mapping,
    normalize_row,
)

logger = logging.getLogger("services.document_parser.facturas.list_parser")

try:
    import pandas as pd

    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

# Limites defensivos por defecto (LOOP 10) -- el caller (business_service)
# puede pasar limites mas estrictos segun settings del tenant/plan.
DEFAULT_MAX_ROWS = 50_000

SUPPORTED_FORMATS = ("csv", "xls", "xlsx")


class InvoiceListParseError(ValueError):
    """Error al parsear un listado DIAN (archivo invalido, vacio, formato no soportado)."""


def _detect_csv_delimiter(sample: str) -> str:
    """
    Detecta el delimitador real de un CSV probando csv.Sniffer primero
    (mas robusto que buscar substrings) con fallback a conteo simple.

    LOOP 3: coma, punto y coma y tabulacion.
    """
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        pass

    counts = {d: sample.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def _strip_bom(text: str) -> str:
    return text.lstrip("﻿")


def _rows_from_csv(content: bytes, max_rows: int) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """
    Convierte CSV crudo en (rows_raw, headers, warnings).

    - UTF-8 con BOM tolerado (y fallback latin-1 si UTF-8 falla).
    - Delimitador autodetectado (coma, punto y coma, tab, pipe).
    - Todo se lee como texto (dtype=str) -- NIT, CUFE y consecutivos NUNCA
      se convierten a float (LOOP 3: "no convertir NIT/consecutivos a float").
    - Filas completamente vacias se descartan; el resto se preserva 1:1.
    """
    warnings: list[str] = []
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1", errors="replace")
        warnings.append("encoding_fallback_latin1")

    text = _strip_bom(text)
    if not text.strip():
        raise InvoiceListParseError("El archivo CSV esta vacio.")

    sample = text[:4096]
    delimiter = _detect_csv_delimiter(sample)

    if not HAS_PANDAS:
        raise InvoiceListParseError(
            "pandas no esta instalado. Instala con: pip install pandas"
        )

    try:
        df = pd.read_csv(
            io.StringIO(text),
            delimiter=delimiter,
            dtype=str,
            keep_default_na=False,
            na_values=[""],
            nrows=max_rows + 1,  # +1 para poder detectar "excede el limite"
            engine="python",
        )
    except Exception as exc:
        raise InvoiceListParseError(f"Error al leer CSV: {exc}") from exc

    if len(df) > max_rows:
        raise InvoiceListParseError(
            f"El archivo supera el limite de {max_rows} filas permitidas."
        )

    headers = [str(c) for c in df.columns]
    # dropna(how="all") -- solo filas donde TODAS las columnas estan vacias
    # se descartan; una fila con un solo valor se conserva (LOOP 3 gate).
    df = df.dropna(how="all")

    rows_raw = df.to_dict(orient="records")
    return rows_raw, headers, warnings


def _rows_from_excel(
    content: bytes, filename: str | None, sheet_name: str | int | None, max_rows: int
) -> tuple[list[dict[str, Any]], list[str], list[str], str | None]:
    """
    Convierte Excel (.xls/.xlsx) crudo en (rows_raw, headers, warnings, sheet_used).

    - .xlsx -> engine openpyxl; .xls -> engine xlrd (LOOP 3: "openpyxl no es
      el lector apropiado para .xls" -- PLAN H7).
    - Primera fila como encabezado por defecto; permite elegir hoja.
    - Identificadores (NIT/CUFE/consecutivos) preservados como texto
      cuando la celda ya es texto; Excel no distingue "numero vs texto con
      forma de numero" a nivel de celda, asi que esto es lo maximo que se
      puede garantizar sin asumir de mas sobre el archivo del usuario.
    """
    if not HAS_PANDAS:
        raise InvoiceListParseError(
            "pandas no esta instalado. Instala con: pip install pandas openpyxl"
        )

    is_xls = bool(filename) and filename.lower().endswith(".xls") and not filename.lower().endswith(
        ".xlsx"
    )
    engine = "xlrd" if is_xls else "openpyxl"

    warnings: list[str] = []
    try:
        excel_file = pd.ExcelFile(io.BytesIO(content), engine=engine)
    except ImportError as exc:
        raise InvoiceListParseError(
            f"Falta el engine '{engine}' para leer este archivo Excel: {exc}"
        ) from exc
    except Exception as exc:
        raise InvoiceListParseError(f"Error al abrir el archivo Excel: {exc}") from exc

    sheet_names = excel_file.sheet_names
    if not sheet_names:
        raise InvoiceListParseError("El archivo Excel no contiene hojas.")

    sheet_to_read: str | int = sheet_name if sheet_name is not None else sheet_names[0]
    if isinstance(sheet_to_read, str) and sheet_to_read not in sheet_names:
        raise InvoiceListParseError(
            f"La hoja '{sheet_to_read}' no existe. Hojas disponibles: {sheet_names}"
        )

    try:
        df = excel_file.parse(sheet_name=sheet_to_read, dtype=str, keep_default_na=False, na_values=[""])
    except Exception as exc:
        raise InvoiceListParseError(f"Error al leer la hoja de Excel: {exc}") from exc

    if df.shape[1] == 0:
        raise InvoiceListParseError("La hoja de Excel esta vacia (sin columnas).")

    if len(df) > max_rows:
        raise InvoiceListParseError(
            f"El archivo supera el limite de {max_rows} filas permitidas."
        )

    headers = [str(c) for c in df.columns]
    df = df.dropna(how="all")

    if df.empty:
        warnings.append("sheet_empty_after_dropna")

    rows_raw = df.to_dict(orient="records")
    sheet_used = str(sheet_to_read) if isinstance(sheet_to_read, str) else sheet_names[sheet_to_read]
    return rows_raw, headers, warnings, sheet_used


def detect_list_format(filename: str | None, content: bytes) -> str:
    """
    Detecta el formato del listado por extension (con fallback a magic
    bytes para XLSX/XLS, que son binarios y no dependen del nombre).
    """
    ext = (filename or "").rsplit(".", 1)[-1].lower() if filename and "." in filename else ""
    if ext in SUPPORTED_FORMATS:
        return ext

    if content.startswith(b"PK\x03\x04"):
        return "xlsx"
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"

    # Sin extension reconocida y sin magic bytes de Excel: se asume CSV
    # (texto plano) -- se valida de verdad al intentar parsear.
    return "csv"


def parse_invoice_list(
    content: bytes,
    filename: str | None = None,
    media_type: str | None = None,
    mapping: dict[str, str] | None = None,
    sheet_name: str | int | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> dict[str, Any]:
    """
    Parsea un listado DIAN (CSV/XLS/XLSX) a N DIANInvoiceListRow (LOOP 3).

    Args:
        content: contenido crudo del archivo en bytes.
        filename: nombre original (para detectar formato si media_type no viene).
        media_type: "csv"|"xls"|"xlsx" si ya se detecto antes (opcional).
        mapping: override manual {header_original: campo_contrato} (LOOP 4,
            mapeo interactivo) -- si se da, se usa EN VEZ de build_column_mapping().
        sheet_name: hoja a leer para Excel (nombre o indice); None = primera hoja.
        max_rows: limite defensivo de filas (LOOP 10).

    Returns:
        {
            "document_type": "invoice.list.dian",
            "format": "csv"|"xls"|"xlsx",
            "sheet": str|None,
            "rows": [DIANInvoiceListRow, ...],
            "row_count": int,
            "mapping": {header_original: campo_contrato},
            "columns": [header_original, ...],
            "warnings": [str, ...],
        }

    Raises:
        InvoiceListParseError: archivo vacio/invalido/formato no soportado/excede limites.
    """
    if not content:
        raise InvoiceListParseError("El archivo esta vacio.")

    fmt = media_type if media_type in SUPPORTED_FORMATS else detect_list_format(filename, content)
    if fmt not in SUPPORTED_FORMATS:
        raise InvoiceListParseError(
            f"Formato no soportado para listado DIAN: {fmt}. Soporta: {SUPPORTED_FORMATS}"
        )

    sheet_used: str | None = None
    if fmt == "csv":
        rows_raw, headers, warnings = _rows_from_csv(content, max_rows)
    else:
        rows_raw, headers, warnings, sheet_used = _rows_from_excel(
            content, filename, sheet_name, max_rows
        )

    if not headers:
        raise InvoiceListParseError("No se pudieron detectar columnas en el archivo.")

    column_mapping = dict(mapping) if mapping else build_column_mapping(headers)
    if not column_mapping:
        warnings.append("no_columns_mapped")

    rows: list[dict[str, Any]] = []
    for idx, raw_row in enumerate(rows_raw, start=1):
        rows.append(normalize_row(raw_row, column_mapping, row_number=idx))

    logger.info(
        "invoice_list_parsed",
        extra={
            "format": fmt,
            "sheet": sheet_used,
            "row_count": len(rows),
            "columns_detected": len(headers),
            "columns_mapped": len(column_mapping),
        },
    )

    return {
        "document_type": "invoice.list.dian",
        "format": fmt,
        "sheet": sheet_used,
        "rows": rows,
        # Filas tal cual vinieron del archivo (header_original -> valor),
        # SIN pasar por normalize_row() -- LOOP 5: FacturaImportRow.raw_data
        # debe conservar el original real, no una copia de lo normalizado.
        "rows_raw": rows_raw,
        "row_count": len(rows),
        "mapping": column_mapping,
        "columns": headers,
        "warnings": warnings,
    }


def list_excel_sheets(content: bytes, filename: str | None = None) -> list[str]:
    """Devuelve los nombres de hoja disponibles en un archivo Excel (para LOOP 4 UI)."""
    if not HAS_PANDAS:
        raise InvoiceListParseError("pandas no esta instalado.")

    is_xls = bool(filename) and filename.lower().endswith(".xls") and not filename.lower().endswith(
        ".xlsx"
    )
    engine = "xlrd" if is_xls else "openpyxl"
    try:
        excel_file = pd.ExcelFile(io.BytesIO(content), engine=engine)
    except Exception as exc:
        raise InvoiceListParseError(f"Error al abrir el archivo Excel: {exc}") from exc
    return excel_file.sheet_names
