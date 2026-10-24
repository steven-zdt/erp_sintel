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


def contacto_representante(
    datos: dict[str, Any], correo: str | None, telefono: str | None = None
) -> dict[str, Any] | None:
    """Contacto con el representante legal del RUT (principal = codigo 18). El RUT no trae su correo: se usa
    el que se indique (normalmente el de la empresa). Sin representante o sin correo -> None."""
    reps = datos.get("representantes") or []
    rep = next((r for r in reps if (r.get("representacion") or {}).get("codigo") == "18"), None)
    rep = rep or (reps[0] if reps else None)
    if not rep or not correo:
        return None
    nombre = " ".join(
        p
        for p in (
            rep.get("primer_nombre"),
            rep.get("otros_nombres"),
            rep.get("primer_apellido"),
            rep.get("segundo_apellido"),
        )
        if p
    ).title()
    if not nombre:
        return None
    return {
        "nombre_completo": nombre[:180],
        "cargo": "Representante legal",
        "email": correo,
        "telefono": telefono or "",
        "is_principal": True,
        "es_representante_legal": True,
        "activo": True,
    }


def sugerencia_cliente(datos: dict[str, Any]) -> dict[str, Any] | None:
    """Lo que el formulario de clientes debe precargar: campos del cliente (NIT sin DV, como lo guarda el ERP),
    el DV y el contacto del representante legal. None si el resultado no tiene lo minimo."""
    try:
        cliente = a_cliente(datos)
    except KeyError, TypeError:
        return None
    cliente["numero_documento"] = datos["identificacion"]["nit"]
    return {
        "cliente": cliente,
        "dv": datos["identificacion"].get("dv"),
        "contacto_representante": contacto_representante(
            datos, cliente["email"], cliente["telefono"]
        ),
        "ciiu_principal": ((datos.get("actividades_economicas") or {}).get("principal") or {}).get(
            "ciiu"
        ),
    }
