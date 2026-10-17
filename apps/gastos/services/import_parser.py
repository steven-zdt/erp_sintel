"""
Parser de archivos Excel/CSV para alta masiva de gastos (Documentos Soporte).

PLAN_IMPORTAR_EXPORTAR_GASTOS_EXCEL_CSV_LOOP.md. Mismo mirror que
`apps/empleados/services/import_parser.py`.
"""

from __future__ import annotations

import math
from typing import Any

from services.document_parser.normalizers import (
    normalize_csv_to_dataframe,
    normalize_excel_to_dataframe,
)

# Columnas de la plantilla, ya en snake_case.
COLUMNS = (
    "proveedor_nit",
    "numero_resolucion",
    "fecha",
    "subtotal",
    "numero_documento_proveedor",
    "categoria_contable",
    "descripcion",
    "sede",
    "facturable",
)

MAX_ROWS = 2000


class GastoImportParsingError(Exception):
    """El archivo no se pudo leer, esta vacio, o no tiene ninguna columna reconocida."""


def detectar_formato(filename: str) -> str:
    nombre = (filename or "").lower()
    if nombre.endswith(".csv"):
        return "csv"
    if nombre.endswith(".xlsx"):
        return "xlsx"
    if nombre.endswith(".xls"):
        return "xls"
    raise GastoImportParsingError("Formato de archivo no soportado -- use .xlsx, .xls o .csv.")


def _valor_celda(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float) and math.isnan(valor):
        return ""
    texto = str(valor).strip()
    if texto.lower() == "nan":
        return ""
    sin_signo = texto[1:] if texto.startswith("-") else texto
    if texto.endswith(".0") and sin_signo[:-2].isdigit():
        texto = texto[:-2]
    return texto


def parsear_archivo(content: bytes, filename: str) -> list[dict[str, Any]]:
    """Convierte un archivo .xlsx/.xls/.csv en una lista de dicts, una por
    fila. Solo lectura -- no toca ningun modelo."""
    formato = detectar_formato(filename)

    df = (
        normalize_csv_to_dataframe(content)
        if formato == "csv"
        else normalize_excel_to_dataframe(content)
    )

    if df is None:
        raise GastoImportParsingError("pandas/openpyxl no estan instalados en este entorno.")
    if df.empty:
        raise GastoImportParsingError("El archivo esta vacio.")
    if len(df) > MAX_ROWS:
        raise GastoImportParsingError(
            f"El archivo tiene {len(df)} filas, el maximo soportado es {MAX_ROWS}. "
            "Divida el archivo en lotes mas pequenos."
        )

    columnas_reconocidas = [c for c in COLUMNS if c in df.columns]
    if not columnas_reconocidas:
        raise GastoImportParsingError(
            "Ninguna columna del archivo coincide con la plantilla esperada "
            f"({', '.join(COLUMNS)}). Descargue la plantilla e intente de nuevo."
        )

    filas = []
    for _, row in df.iterrows():
        fila = {col: _valor_celda(row[col]) for col in columnas_reconocidas}
        filas.append(fila)
    return filas
