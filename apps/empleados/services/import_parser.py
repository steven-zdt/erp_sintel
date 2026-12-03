"""
Parser de archivos Excel/CSV para alta masiva de empleados.

PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 2). Reutiliza las
funciones genericas de normalizacion de `apps/services/document_parser/
normalizers.py` (deteccion de encoding/delimitador, DataFrame limpio con
columnas ya en snake_case) -- NO reutiliza `parse_to_dto()` de ese paquete
porque esta hecho a la medida de facturas/UBL (numero/cufe/emisor/receptor/
totales), no de un listado de personas. Aqui solo hace falta "archivo
tabular -> lista de dicts por fila", que es exactamente lo que ya dan
`normalize_excel_to_dataframe`/`normalize_csv_to_dataframe`.
"""

from __future__ import annotations

import math
from typing import Any

from services.document_parser.normalizers import (
    normalize_csv_to_dataframe,
    normalize_excel_to_dataframe,
)

# Columnas de la plantilla, ya en snake_case -- normalize_*_to_dataframe()
# normaliza los headers reales ("Tipo Documento" -> "tipo_documento") antes
# de llegar aqui, asi que estas claves coinciden 1:1 con la plantilla.
COLUMNS = (
    "tipo_documento",
    "numero_documento",
    "primer_nombre",
    "segundo_nombre",
    "primer_apellido",
    "segundo_apellido",
    "email",
    "telefono",
    "fecha_ingreso",
    "eps",
    "afp",
    "arl",
    "nivel_riesgo_arl",
    "sede",
    "area",
)

# Por encima de este numero de filas se rechaza el archivo -- a diferencia
# de facturas (ASYNC_ROW_THRESHOLD=500, delega a Celery por encima de eso),
# aqui NO se construye una cola asincrona sin evidencia de que haga falta
# (Karpathy: no abstraccion especulativa). Si algun dia se necesita
# importar mas de esto de una sola vez, se revisita con datos reales.
MAX_ROWS = 2000


class EmpleadoImportParsingError(Exception):
    """El archivo no se pudo leer, esta vacio, o no tiene ninguna columna reconocida."""


def detectar_formato(filename: str) -> str:
    nombre = (filename or "").lower()
    if nombre.endswith(".csv"):
        return "csv"
    if nombre.endswith(".xlsx"):
        return "xlsx"
    if nombre.endswith(".xls"):
        return "xls"
    raise EmpleadoImportParsingError("Formato de archivo no soportado -- use .xlsx, .xls o .csv.")


def _valor_celda(valor: Any) -> str:
    """Convierte un valor de celda de pandas a texto limpio.

    Defensivo contra un caso real de pandas: una columna de texto con
    numeros (ej. numero_documento) puede inferirse como float64 si hay
    celdas vacias en la columna, agregando un ".0" al final
    (ej. "12345.0") -- se recorta explicitamente, nunca se deja pasar
    asi al validador.
    """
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
    """
    Convierte un archivo .xlsx/.xls/.csv en una lista de dicts, una por
    fila, con las claves de `COLUMNS` que si vinieron en el archivo (las
    que no vengan simplemente no estan en el dict de esa fila -- la
    validacion de campos obligatorios ocurre despues, en
    `import_batch_business_service.py`).

    Solo lectura del archivo -- no toca ningun modelo.
    """
    formato = detectar_formato(filename)

    df = (
        normalize_csv_to_dataframe(content)
        if formato == "csv"
        else normalize_excel_to_dataframe(content)
    )

    if df is None:
        raise EmpleadoImportParsingError("pandas/openpyxl no estan instalados en este entorno.")
    if df.empty:
        raise EmpleadoImportParsingError("El archivo esta vacio.")
    if len(df) > MAX_ROWS:
        raise EmpleadoImportParsingError(
            f"El archivo tiene {len(df)} filas, el maximo soportado es {MAX_ROWS}. "
            "Divida el archivo en lotes mas pequenos."
        )

    columnas_reconocidas = [c for c in COLUMNS if c in df.columns]
    if not columnas_reconocidas:
        raise EmpleadoImportParsingError(
            "Ninguna columna del archivo coincide con la plantilla esperada "
            f"({', '.join(COLUMNS)}). Descargue la plantilla e intente de nuevo."
        )

    filas = []
    for _, row in df.iterrows():
        fila = {col: _valor_celda(row[col]) for col in columnas_reconocidas}
        filas.append(fila)
    return filas
