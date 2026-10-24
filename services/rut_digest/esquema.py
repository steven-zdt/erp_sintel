"""JSON Schema 1.0 del resultado normalizado y su validacion (sin dependencias externas)."""

from __future__ import annotations

from typing import Any

from .contracts import ESQUEMA_VERSION
from .validators import ciiu_valido, correo_valido, dv_coincide, fecha_iso_valida

BLOQUES_OBLIGATORIOS = ("origen", "identificacion", "ubicacion", "responsabilidades")

JSON_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "RutDigest",
    "type": "object",
    "required": ["esquema_version", *BLOQUES_OBLIGATORIOS],
    "properties": {
        "esquema_version": {"const": ESQUEMA_VERSION},
        "origen": {"type": "object"},
        "identificacion": {
            "type": "object",
            "required": ["nit", "dv", "tipo_contribuyente", "razon_social"],
            "properties": {
                "nit": {"type": "string", "pattern": "^[0-9]{1,15}$"},
                "dv": {"type": "integer", "minimum": 0, "maximum": 9},
                "tipo_contribuyente": {"enum": ["PERSONA_JURIDICA", "PERSONA_NATURAL"]},
                "razon_social": {"type": "string", "minLength": 1},
            },
        },
        "ubicacion": {"type": "object"},
        "actividades_economicas": {"type": "object"},
        "responsabilidades": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["codigo"],
                "properties": {"codigo": {"type": "string", "pattern": "^[0-9]{2}$"}},
            },
        },
        "representantes": {"type": "array"},
        "validaciones": {"type": "object"},
        "confianza": {"type": "object"},
    },
}


def validar(datos: dict[str, Any]) -> list[str]:
    """Devuelve la lista de problemas del resultado (vacia = valido). Incluye controles tributarios."""
    errores: list[str] = []
    if datos.get("esquema_version") != ESQUEMA_VERSION:
        errores.append(f"esquema_version debe ser {ESQUEMA_VERSION}")
    for bloque in BLOQUES_OBLIGATORIOS:
        if bloque not in datos:
            errores.append(f"falta el bloque {bloque}")
    ident = datos.get("identificacion") or {}
    nit = str(ident.get("nit") or "")
    if not nit.isdigit():
        errores.append("identificacion.nit debe contener solo digitos")
    elif not dv_coincide(nit, ident.get("dv")):
        errores.append("el DV no coincide con el NIT")
    if ident.get("tipo_contribuyente") not in ("PERSONA_JURIDICA", "PERSONA_NATURAL"):
        errores.append("identificacion.tipo_contribuyente invalido")
    if not ident.get("razon_social"):
        errores.append("identificacion.razon_social vacia")
    correo = (datos.get("ubicacion") or {}).get("correo_electronico")
    if correo and not correo_valido(correo):
        errores.append("ubicacion.correo_electronico invalido")
    act = datos.get("actividades_economicas") or {}
    for clave in ("principal", "secundaria"):
        item = act.get(clave)
        if item and not ciiu_valido(item.get("ciiu")):
            errores.append(f"actividades_economicas.{clave}.ciiu invalido")
        if item and item.get("fecha_inicio") and not fecha_iso_valida(item["fecha_inicio"]):
            errores.append(f"actividades_economicas.{clave}.fecha_inicio invalida")
    for o in act.get("otras") or []:
        if not ciiu_valido(o.get("ciiu")):
            errores.append("actividades_economicas.otras: ciiu invalido")
    for r in datos.get("responsabilidades") or []:
        if not (str(r.get("codigo", "")).isdigit() and len(str(r["codigo"])) == 2):
            errores.append(f"responsabilidad con codigo invalido: {r.get('codigo')!r}")
    return errores
