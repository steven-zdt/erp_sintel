"""Serializacion del resultado normalizado a JSON, CSV (clave,valor aplanado) y XML."""

from __future__ import annotations

import csv
import io
import json
from typing import Any
from xml.etree import ElementTree as ET

FORMATOS = {"json": "application/json", "csv": "text/csv", "xml": "application/xml"}


def a_json(datos: dict[str, Any]) -> str:
    return json.dumps(datos, ensure_ascii=False, indent=2)


def aplanar(datos: Any, prefijo: str = "") -> list[tuple[str, Any]]:
    """Lista de pares (ruta.con.puntos, valor); las listas se indexan: `responsabilidades.0.codigo`."""
    pares: list[tuple[str, Any]] = []
    if isinstance(datos, dict):
        for k, v in datos.items():
            pares += aplanar(v, f"{prefijo}.{k}" if prefijo else str(k))
    elif isinstance(datos, list):
        for i, v in enumerate(datos):
            pares += aplanar(v, f"{prefijo}.{i}")
    else:
        pares.append((prefijo, datos))
    return pares


def a_csv(datos: dict[str, Any]) -> str:
    salida = io.StringIO()
    w = csv.writer(salida, lineterminator="\n")
    w.writerow(["campo", "valor"])
    for ruta, valor in aplanar(datos):
        w.writerow([ruta, "" if valor is None else valor])
    return salida.getvalue()


def _a_xml(padre: ET.Element, nombre: str, valor: Any) -> None:
    if isinstance(valor, dict):
        nodo = ET.SubElement(padre, nombre)
        for k, v in valor.items():
            _a_xml(nodo, k, v)
    elif isinstance(valor, list):
        nodo = ET.SubElement(padre, nombre)
        for v in valor:
            _a_xml(nodo, "item", v)
    else:
        nodo = ET.SubElement(padre, nombre)
        if valor is not None:
            nodo.text = str(valor).lower() if isinstance(valor, bool) else str(valor)


def a_xml(datos: dict[str, Any]) -> str:
    raiz = ET.Element("rut")
    for k, v in datos.items():
        _a_xml(raiz, k, v)
    ET.indent(raiz)
    return ET.tostring(raiz, encoding="unicode", xml_declaration=False)


def serializar(datos: dict[str, Any], formato: str = "json") -> tuple[str, str]:
    """Devuelve (contenido, content_type). Formato desconocido -> ValueError."""
    if formato not in FORMATOS:
        raise ValueError(f"formato no soportado: {formato}")
    contenido = {"json": a_json, "csv": a_csv, "xml": a_xml}[formato](datos)
    return contenido, FORMATOS[formato]
