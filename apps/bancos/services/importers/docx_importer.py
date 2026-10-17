"""
Importador DOCX (PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_
CXC_CXP_UI_LOOP.md, LOOP 8, BAN-P1-03, 2026-10-07).

Estrategia: a diferencia de PDF (texto libre por linea), un extracto
bancario exportado a Word casi siempre llega como una tabla real
(`document.tables`) -- `python-docx` expone esas celdas directamente, sin
necesidad de heuristicas de layout visual. Se escanea CADA tabla del
documento y se reconoce como "tabla de movimientos" la primera fila cuyas
celdas contengan encabezados reconocibles (mismos alias que CSV/XLSX:
FECHA/DESCRIPCION/VALOR/SALDO, mas contraparte -- BAN-P1-02). Un documento
puede tener varias tablas (ej. tabla de resumen + tabla de movimientos);
las que no tienen encabezado reconocible se ignoran sin bloquear el
archivo completo.

No declara soporte universal de todos los bancos (mismo principio que
pdf_importer.py) -- es un parser generico best-effort para tablas con una
columna de fecha, una de descripcion, una de valor (ya firmado, no
debito/credito separado) y una de saldo.
"""

import contextlib
import datetime
import hashlib
import re
import unicodedata

from apps.bancos.services.importers.base import (
    BankStatementImporter,
    NormalizedBankStatement,
    NormalizedBankTransaction,
    StatementParsingError,
)
from apps.bancos.services.parsing.money import parse_money

try:
    import docx as _python_docx

    HAS_PYTHON_DOCX = True
except ImportError:  # pragma: no cover - python-docx es dependencia obligatoria del proyecto
    HAS_PYTHON_DOCX = False

_HEADER_ALIASES = {
    "fecha": "fecha",
    "date": "fecha",
    "descripcion": "descripcion",
    "detalle": "descripcion",
    "concepto": "descripcion",
    "description": "descripcion",
    "sucursal": "sucursal",
    "oficina": "sucursal",
    "agencia": "sucursal",
    "dcto": "dcto",
    "dcto.": "dcto",
    "documento": "dcto",
    "referencia": "dcto",
    "valor": "valor",
    "monto": "valor",
    "amount": "valor",
    "saldo": "saldo",
    "balance": "saldo",
    "cuenta origen": "contraparte_cuenta",
    "cuenta destino": "contraparte_cuenta",
    "cuenta ordenante": "contraparte_cuenta",
    "cuenta beneficiario": "contraparte_cuenta",
    "nit ordenante": "contraparte_nit",
    "nit beneficiario": "contraparte_nit",
    "nit contraparte": "contraparte_nit",
    "nombre ordenante": "contraparte_nombre",
    "nombre beneficiario": "contraparte_nombre",
    "nombre contraparte": "contraparte_nombre",
    "banco origen": "contraparte_banco",
    "banco destino": "contraparte_banco",
    "banco contraparte": "contraparte_banco",
}

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%Y/%m/%d")
_SHORT_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})$")


def _norm(texto) -> str:
    texto = (str(texto) if texto is not None else "").strip().lower()
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )


def _parse_fecha(texto: str):
    """Devuelve (date|None, dia_sin_anio|None, mes_sin_anio|None)."""
    texto = (texto or "").strip()
    m = _SHORT_DATE_RE.match(texto)
    if m:
        return None, int(m.group(1)), int(m.group(2))
    for fmt in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(texto, fmt).date(), None, None
        except ValueError:
            continue
    return None, None, None


def _mapear_encabezado(celdas_texto: list) -> dict:
    """Devuelve {campo: indice_columna} si la fila tiene encabezados
    reconocibles de FECHA+VALOR+SALDO, o {} si no es una fila de encabezado."""
    columnas = {}
    for idx, texto in enumerate(celdas_texto):
        campo = _HEADER_ALIASES.get(_norm(texto))
        if campo and campo not in columnas:
            columnas[campo] = idx
    if {"fecha", "valor", "saldo"} <= columnas.keys():
        return columnas
    return {}


class DOCXBankStatementImporter(BankStatementImporter):
    formato = "DOCX"
    extensiones = (".docx",)

    def importar(self, archivo, nombre_archivo: str) -> NormalizedBankStatement:
        contenido_bytes = archivo.read()
        if hasattr(archivo, "seek"):
            with contextlib.suppress(Exception):
                archivo.seek(0)

        # Un .docx es un ZIP (firma binaria PK\x03\x04) -- nunca confiar solo
        # en la extension del nombre de archivo.
        if not contenido_bytes.startswith(b"PK\x03\x04"):
            raise StatementParsingError(
                "El archivo no es un DOCX valido (firma binaria ZIP no encontrada)."
            )

        if not HAS_PYTHON_DOCX:  # pragma: no cover
            raise StatementParsingError(
                "python-docx no esta disponible en este entorno para procesar archivos Word."
            )

        import io

        try:
            documento = _python_docx.Document(io.BytesIO(contenido_bytes))
        except Exception as exc:
            raise StatementParsingError(
                f"No se pudo leer el archivo DOCX (corrupto o formato no valido): {exc}"
            ) from exc

        resultado = NormalizedBankStatement(
            source_format=self.formato,
            source_file_name=nombre_archivo or "",
            source_file_hash=hashlib.sha256(contenido_bytes).hexdigest(),
        )

        fila_num = 0
        tablas_con_movimientos = 0
        for tabla in documento.tables:
            filas = [[celda.text.strip() for celda in fila.cells] for fila in tabla.rows]
            if not filas:
                continue

            columnas = {}
            inicio_datos = None
            for i, fila in enumerate(filas):
                columnas = _mapear_encabezado(fila)
                if columnas:
                    inicio_datos = i + 1
                    break
            if not columnas:
                continue  # Tabla sin encabezado reconocible (ej. resumen) -- se ignora.

            tablas_con_movimientos += 1

            def _get(fila, campo, columnas=columnas):
                idx = columnas.get(campo)
                if idx is None or idx >= len(fila):
                    return ""
                return (fila[idx] or "").strip()

            for fila in filas[inicio_datos:]:
                fila_num += 1
                resultado.filas_leidas += 1
                fecha_txt = _get(fila, "fecha")
                if not fecha_txt:
                    resultado.filas_omitidas += 1
                    continue
                try:
                    fecha, dia_sin_anio, mes_sin_anio = _parse_fecha(fecha_txt)
                    if fecha is None and dia_sin_anio is None:
                        raise ValueError(f"Fecha no reconocida: '{fecha_txt}'")

                    transaccion = NormalizedBankTransaction(
                        fecha=fecha,
                        descripcion=_get(fila, "descripcion"),
                        sucursal=_get(fila, "sucursal") or None,
                        dcto=_get(fila, "dcto") or None,
                        valor=parse_money(_get(fila, "valor")),
                        saldo=parse_money(_get(fila, "saldo")),
                        source_row_number=fila_num,
                        dia_sin_anio=dia_sin_anio,
                        mes_sin_anio=mes_sin_anio,
                        contraparte_cuenta=_get(fila, "contraparte_cuenta") or None,
                        contraparte_nit=_get(fila, "contraparte_nit") or None,
                        contraparte_nombre=_get(fila, "contraparte_nombre") or None,
                        contraparte_banco=_get(fila, "contraparte_banco") or None,
                    )
                    resultado.transactions.append(transaccion)
                    resultado.filas_importadas += 1
                except Exception as exc:
                    resultado.filas_omitidas += 1
                    resultado.errores.append(f"Fila {fila_num}: {exc}")

        if not resultado.transactions:
            if tablas_con_movimientos == 0:
                raise StatementParsingError(
                    "No se encontro ninguna tabla con encabezados reconocibles "
                    "(FECHA/VALOR/SALDO) en el documento DOCX. No se asume soporte "
                    "universal de todos los layouts bancarios en Word."
                )
            raise StatementParsingError(
                "No se encontraron transacciones validas en el archivo DOCX."
            )

        return resultado
