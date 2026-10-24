"""
Mapeo del resultado normalizado a los payloads de terceros del ERP (reglas propuestas).

Reglas fiscales PENDIENTES DE VALIDAR con contabilidad (ver PLAN_RUT_DIGEST.md, seccion 5).
No importa modelos de Django: devuelve diccionarios con los nombres de campo de `clientes.Cliente`.
"""

from __future__ import annotations

from typing import Any

RESP_RETENEDOR = {"07", "09"}
RESP_REGIMEN_SIMPLE = "47"
RESP_IVA = "48"


def regimen_tributario(codigos: set[str]) -> str:
    if RESP_REGIMEN_SIMPLE in codigos:
        return "SIMPLE"
    return "ORDINARIO" if RESP_IVA in codigos else "NO_RESP"


def nombre_completo(ident: dict[str, Any]) -> str:
    partes = (
        ident.get("primer_nombre"),
        ident.get("otros_nombres"),
        ident.get("primer_apellido"),
        ident.get("segundo_apellido"),
    )
    return " ".join(p for p in partes if p)


def a_cliente(datos: dict[str, Any]) -> dict[str, Any]:
    ident = datos["identificacion"]
    ubic = datos.get("ubicacion") or {}
    codigos = {r["codigo"] for r in datos.get("responsabilidades", [])}
    juridica = ident["tipo_contribuyente"] == "PERSONA_JURIDICA"
    razon = (
        ident.get("razon_social") if juridica else (nombre_completo(ident) or ident["razon_social"])
    )
    return {
        "tipo_persona": "JURIDICA" if juridica else "NATURAL",
        "tipo_documento": "NIT",
        "numero_documento": f"{ident['nit']}-{ident['dv']}",
        "razon_social": razon,
        "nombre_comercial": ident.get("nombre_comercial") or razon,
        "regimen_tributario": regimen_tributario(codigos),
        "es_retenedor": bool(codigos & RESP_RETENEDOR),
        "email": ubic.get("correo_electronico") or "",
        "telefono": ubic.get("telefono_1") or "",
        "direccion": ubic.get("direccion_principal") or "",
        "ciudad": ubic.get("ciudad") or "",
    }
