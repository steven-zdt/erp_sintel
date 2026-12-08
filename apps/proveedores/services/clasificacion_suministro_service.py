"""
Clasificacion masiva de proveedores por tipo de suministro, desde un CSV.

Se descarga la lista (una columna por tipo), una persona marca con «X» y se vuelve a subir. Solo actualiza
`tipos_suministro` de proveedores que ya existen (nunca crea ni toca otro dato). Una fila sin marcas no cambia
nada: dejarla en blanco no borra lo que el proveedor ya declaraba (sin certeza no se asume).
"""

import csv
import io

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.core.tipos_suministro import TIPOS_SUMINISTRO
from apps.proveedores.models import Proveedor

from .business_service import ProveedorBusinessService
from .crud_service import ProveedorCRUDService

_BASE = ("Tipo Documento", "Numero Documento", "Razon Social")
_MARCAS = {"X", "SI", "SÍ", "1"}
_SIN_MARCA = {"", "NO", "0"}
MAX_FILAS = 2000


def _celda(valor) -> str:
    """Una razon social que empieza como formula no debe ejecutarse al abrir el archivo."""
    texto = str(valor or "")
    return f"'{texto}" if texto[:1] in ("=", "+", "-", "@") else texto


def _normalizar(documento) -> str:
    return ProveedorBusinessService.normalize_document_number(documento)


def generar_csv() -> str:
    buffer = io.StringIO()
    # `;` y BOM: asi lo abre Excel en español sin partir mal las columnas ni dañar las tildes.
    buffer.write("\ufeff")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([*_BASE, *(nombre for _, nombre in TIPOS_SUMINISTRO)])
    for p in Proveedor.objects.only(
        "tipo_documento", "numero_documento", "razon_social", "tipos_suministro"
    ).order_by("razon_social"):
        actuales = set(p.tipos_suministro or [])
        writer.writerow(
            [p.tipo_documento, _celda(p.numero_documento), _celda(p.razon_social)]
            + ["X" if codigo in actuales else "" for codigo, _ in TIPOS_SUMINISTRO]
        )
    return buffer.getvalue()


def _leer(contenido: bytes) -> list[dict]:
    try:
        texto = contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = contenido.decode("cp1252", errors="replace")
    primera = texto.split("\n", 1)[0]
    separador = ";" if primera.count(";") >= primera.count(",") else ","
    lector = csv.DictReader(io.StringIO(texto), delimiter=separador)
    encabezados = [str(h or "").strip() for h in (lector.fieldnames or [])]
    requeridos = [*_BASE[:2], *(nombre for _, nombre in TIPOS_SUMINISTRO)]
    faltan = [c for c in requeridos if c not in encabezados]
    if faltan:
        raise ValidationError(
            {
                "file": f"Faltan columnas: {', '.join(faltan)}. Use el archivo que descarga el sistema."
            }
        )
    lector.fieldnames = encabezados
    filas = list(lector)
    if len(filas) > MAX_FILAS:
        raise ValidationError({"file": f"El archivo supera las {MAX_FILAS} filas."})
    return filas


def procesar(contenido: bytes, aplicar: bool = False) -> dict:
    """Vista previa (`aplicar=False`) o aplicacion. Las filas con error no se aplican; las demas si."""
    filas = _leer(contenido)
    existentes = {
        (p.tipo_documento, _normalizar(p.numero_documento)): p for p in Proveedor.objects.all()
    }
    cambios, errores, vistos = [], [], set()
    sin_cambios = sin_marcas = 0

    for numero, fila in enumerate(filas, start=2):  # la fila 1 es el encabezado
        clave = (
            str(fila.get("Tipo Documento") or "").strip().upper(),
            _normalizar(str(fila.get("Numero Documento") or "").lstrip("'")),
        )
        documento = " ".join(clave).strip()

        def error(motivo, fila_n=numero, doc=documento):
            errores.append({"fila": fila_n, "documento": doc, "motivo": motivo})

        marcas = {
            codigo: str(fila.get(nombre) or "").strip().upper()
            for codigo, nombre in TIPOS_SUMINISTRO
        }
        if any(v not in _MARCAS | _SIN_MARCA for v in marcas.values()):
            error("Marque con X (o deje vacío) las columnas de tipo.")
            continue
        tipos = [codigo for codigo, valor in marcas.items() if valor in _MARCAS]
        if not tipos:
            sin_marcas += 1
            continue
        proveedor = existentes.get(clave)
        if proveedor is None:
            error("No hay un proveedor con ese tipo y número de documento.")
            continue
        if clave in vistos:
            error("El proveedor está repetido en el archivo.")
            continue
        vistos.add(clave)
        antes = list(proveedor.tipos_suministro or [])
        if set(antes) == set(tipos):
            sin_cambios += 1
            continue
        cambios.append((proveedor, documento, antes, tipos))

    if aplicar:
        with transaction.atomic():
            for proveedor, _, _, tipos in cambios:
                ProveedorCRUDService().update(proveedor, {"tipos_suministro": tipos})

    return {
        "aplicado": aplicar,
        "filas": len(filas),
        "cambios": [
            {"documento": doc, "razon_social": p.razon_social, "antes": antes, "despues": tipos}
            for p, doc, antes, tipos in cambios
        ],
        "sin_cambios": sin_cambios,
        "sin_marcas": sin_marcas,
        "errores": errores,
    }
