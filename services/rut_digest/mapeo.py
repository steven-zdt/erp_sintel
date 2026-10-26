"""
Mapeo del resultado normalizado a los payloads de terceros del ERP (reglas propuestas).

Reglas fiscales PENDIENTES DE VALIDAR con contabilidad (ver PLAN_RUT_DIGEST.md, seccion 5).
No importa modelos de Django: devuelve diccionarios con los nombres de campo de `clientes.Cliente`.
"""

from __future__ import annotations

from typing import Any

from .parser_ocr import normalizar_lugar

RESP_RETENEDOR = {"07", "09"}
RESP_REGIMEN_SIMPLE = "47"
RESP_IVA = "48"
RESP_GRAN_CONTRIBUYENTE = "13"
RESP_AUTORRETENEDOR = "15"


def actividades(datos: dict[str, Any]) -> dict[str, str]:
    """CIIU del RUT como texto de formulario: principal, secundaria y las otras (separadas por coma, sin repetir)."""
    act = datos.get("actividades_economicas") or {}
    principal = (act.get("principal") or {}).get("ciiu") or ""
    secundaria = (act.get("secundaria") or {}).get("ciiu") or ""
    otras: list[str] = []
    for item in act.get("otras") or []:
        codigo = item.get("ciiu") or ""
        if codigo and codigo not in (principal, secundaria) and codigo not in otras:
            otras.append(codigo)
    return {
        "ciiu_principal": principal,
        "ciiu_secundario": secundaria,
        "otras_actividades_ciiu": ",".join(otras),
    }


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
        "departamento": normalizar_lugar((ubic.get("departamento") or {}).get("nombre")) or "",
        "codigo_postal": ubic.get("codigo_postal") or "",
        "telefono_alterno": ubic.get("telefono_2") or "",
        "digito_verificacion": str(ident["dv"]),
        **actividades(datos),
        "responsable_iva": RESP_IVA in codigos,
        "gran_contribuyente": RESP_GRAN_CONTRIBUYENTE in codigos,
        "autoretenedor": RESP_AUTORRETENEDOR in codigos,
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


# Codigos de tipo de documento DIAN -> tipos que usa el ERP para personas (Proveedor/Representante).
TIPO_DOC_DIAN_A_ERP = {"13": "CC", "22": "CE", "41": "PA", "31": "NIT"}


def a_proveedor(datos: dict[str, Any]) -> dict[str, Any]:
    """Resultado normalizado -> campos de `proveedores.Proveedor` (reglas fiscales propuestas, validar con contabilidad).
    `numero_documento` va sin DV (el modelo lo exige asi) y el DV en `digito_verificacion`."""
    base = a_cliente(datos)
    return {
        "tipo_persona": base["tipo_persona"],
        "tipo_documento": "NIT",
        "numero_documento": datos["identificacion"]["nit"],
        "digito_verificacion": base["digito_verificacion"],
        "razon_social": base["razon_social"],
        "nombre_comercial": base["nombre_comercial"],
        "regimen_tributario": base["regimen_tributario"],
        "actividad_economica_ciiu": base["ciiu_principal"],
        "ciiu_secundario": base["ciiu_secundario"],
        "otras_actividades_ciiu": base["otras_actividades_ciiu"],
        "responsable_iva": base["responsable_iva"],
        "gran_contribuyente": base["gran_contribuyente"],
        "autoretenedor": base["autoretenedor"],
        "es_retenedor": base["es_retenedor"],
        "email_contacto": base["email"],
        "telefono_contacto": base["telefono"],
        "telefono_alterno": base["telefono_alterno"],
        "direccion": base["direccion"],
        "ciudad": base["ciudad"],
        "departamento": base["departamento"],
        "codigo_postal": base["codigo_postal"],
    }


def representante_proveedor(
    datos: dict[str, Any], correo: str | None, telefono: str | None = None
) -> dict[str, Any] | None:
    """Representante principal del RUT con los campos de `proveedores.Representante`; None si el RUT no trae su
    numero de identificacion (el Proveedor persona juridica lo exige)."""
    reps = datos.get("representantes") or []
    rep = next((r for r in reps if (r.get("representacion") or {}).get("codigo") == "18"), None)
    rep = rep or (reps[0] if reps else None)
    contacto = contacto_representante(datos, correo, telefono)
    numero = (rep or {}).get("numero_identificacion")
    if not rep or not numero or not contacto:
        return None
    tipo = TIPO_DOC_DIAN_A_ERP.get((rep.get("tipo_documento") or {}).get("codigo") or "", "CC")
    return {
        "tipo_documento": tipo,
        "numero_documento": numero,
        "nombre_completo": contacto["nombre_completo"],
        "email_contacto": contacto["email"],
        "telefono_contacto": contacto["telefono"],
        "cargo": "Representante Legal",
    }


def sugerencia_proveedor(datos: dict[str, Any]) -> dict[str, Any] | None:
    """Lo que el formulario de proveedores debe precargar (ver `sugerencia_cliente`). None si falta lo minimo."""
    try:
        proveedor = a_proveedor(datos)
    except KeyError, TypeError:
        return None
    return {
        "proveedor": proveedor,
        "dv": datos["identificacion"].get("dv"),
        "representante": representante_proveedor(
            datos, proveedor["email_contacto"], proveedor["telefono_contacto"]
        ),
        "ciiu_principal": proveedor["actividad_economica_ciiu"] or None,
    }


def a_empresa(datos: dict[str, Any]) -> dict[str, Any]:
    """Resultado normalizado -> campos de `empresa.Empresa` (la empresa central). `nit` va sin DV.
    `regimen_tributario` usa el vocabulario de Cliente y Proveedor (ORDINARIO/SIMPLE/NO_RESP, decision del usuario);
    la responsabilidad de IVA va aparte en `responsable_iva` y es la que decide el nivel tributario del emisor."""
    base = a_cliente(datos)
    return {
        "razon_social": base["razon_social"],
        "nit": datos["identificacion"]["nit"],
        "dv": base["digito_verificacion"],
        "direccion": base["direccion"],
        "ciudad": base["ciudad"],
        "departamento": base["departamento"],
        "codigo_postal": base["codigo_postal"],
        "email": base["email"],
        "email_contacto": base["email"],
        "telefono": base["telefono"][:20],
        "telefono_alterno": base["telefono_alterno"][:20],
        "regimen_tributario": base["regimen_tributario"],
        "ciiu_principal": base["ciiu_principal"],
        "ciiu_secundario": base["ciiu_secundario"],
        "otras_actividades_ciiu": base["otras_actividades_ciiu"],
        "responsable_iva": base["responsable_iva"],
        "gran_contribuyente": base["gran_contribuyente"],
        "autoretenedor": base["autoretenedor"],
        "es_retenedor": base["es_retenedor"],
        **_identificacion_rut(datos),
    }


def _identificacion_rut(datos: dict[str, Any]) -> dict[str, Any]:
    """Datos de identificacion del RUT que la empresa guarda como campos propios (no solo en `datos_rut`)."""
    ident = datos["identificacion"]
    ubic = datos.get("ubicacion") or {}
    origen = datos.get("origen") or {}
    principal = (datos.get("actividades_economicas") or {}).get("principal") or {}
    reps = datos.get("representantes") or []
    rep = next((r for r in reps if (r.get("representacion") or {}).get("codigo") == "18"), None)
    rep = rep or (reps[0] if reps else {})
    nombre_rep = nombre_completo(
        {
            "primer_nombre": rep.get("primer_nombre"),
            "otros_nombres": rep.get("otros_nombres"),
            "primer_apellido": rep.get("primer_apellido"),
            "segundo_apellido": rep.get("segundo_apellido"),
        }
    ).title()
    return {
        "nombre_comercial": ident.get("nombre_comercial") or "",
        "sigla": ident.get("sigla") or "",
        "tipo_persona": "JURIDICA"
        if ident.get("tipo_contribuyente") == "PERSONA_JURIDICA"
        else "NATURAL",
        "pais": (normalizar_lugar((ubic.get("pais") or {}).get("nombre")) or "Colombia").title(),
        "codigo_municipio": ubic.get("codigo_municipio") or "",
        "direccion_seccional": (ident.get("direccion_seccional") or {}).get("nombre") or "",
        "fecha_inicio_actividad": principal.get("fecha_inicio") or None,
        "responsabilidades_rut": ",".join(
            r["codigo"] for r in datos.get("responsabilidades") or [] if r.get("codigo")
        ),
        "representante_legal_nombre": nombre_rep,
        "representante_legal_tipo_documento": TIPO_DOC_DIAN_A_ERP.get(
            (rep.get("tipo_documento") or {}).get("codigo") or "", ""
        ),
        "representante_legal_documento": rep.get("numero_identificacion") or "",
        "representante_legal_desde": rep.get("fecha_inicio") or None,
        "numero_formulario_rut": origen.get("numero_formulario") or "",
    }


def sugerencia_empresa(datos: dict[str, Any]) -> dict[str, Any] | None:
    """Lo que el formulario de la empresa central debe precargar. None si falta lo minimo."""
    try:
        empresa = a_empresa(datos)
    except KeyError, TypeError:
        return None
    return {
        "empresa": empresa,
        "dv": datos["identificacion"].get("dv"),
        "tipo_persona": "JURIDICA"
        if datos["identificacion"].get("tipo_contribuyente") == "PERSONA_JURIDICA"
        else "NATURAL",
        "ciiu_principal": empresa["ciiu_principal"] or None,
    }
