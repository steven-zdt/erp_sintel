"""
Parametros de gobernanza de las plantillas de cliente (reglas por tipo de persona editables desde la UI).

Cada tipo de persona (NATURAL / JURIDICA) tiene su plantilla vigente: que datos debe traer el
cliente para registrarse, que tipos de documento y regimenes admite y hasta que tarifa de retencion
puede declarar. Los valores por defecto son EXACTAMENTE el comportamiento previo (nada obligatorio,
todo admitido; la persona juridica exige representante legal), asi que sin plantilla el cliente no
cambia. Una plantilla guarda solo un JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.clientes.choices.ambito_plantilla import AMBITOS_PLANTILLA_CLIENTE

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_CLIENTE)

# tipo: "pct" (porcentaje, 0-100), "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer el cliente para registrarse",
        "campos": [
            {"clave": "nombre_comercial", "etiqueta": "Nombre comercial", "tipo": "bool"},
            {
                "clave": "email",
                "etiqueta": "Correo electrónico",
                "tipo": "bool",
                "ayuda": "Correo de facturación.",
            },
            {"clave": "telefono", "etiqueta": "Teléfono", "tipo": "bool"},
            {"clave": "direccion", "etiqueta": "Dirección", "tipo": "bool"},
            {"clave": "ciudad", "etiqueta": "Ciudad", "tipo": "bool"},
            {"clave": "departamento", "etiqueta": "Departamento", "tipo": "bool"},
            {
                "clave": "representante_legal",
                "etiqueta": "Representante legal",
                "tipo": "bool",
                "ayuda": "Al menos un contacto activo marcado como representante legal.",
            },
            {
                "clave": "contacto_comercial",
                "etiqueta": "Contacto comercial",
                "tipo": "bool",
                "ayuda": "Contacto activo a quien van las cotizaciones.",
            },
            {
                "clave": "cuenta_bancaria",
                "etiqueta": "Cuenta bancaria del cliente",
                "tipo": "bool",
                "ayuda": "Al menos una cuenta activa con la que paga.",
            },
        ],
    },
    {
        "seccion": "documento",
        "titulo": "Documentos de identidad admitidos",
        "campos": [
            {"clave": "cc", "etiqueta": "Cédula de ciudadanía", "tipo": "bool"},
            {"clave": "ce", "etiqueta": "Cédula de extranjería", "tipo": "bool"},
            {"clave": "nit", "etiqueta": "NIT", "tipo": "bool"},
            {"clave": "pa", "etiqueta": "Pasaporte", "tipo": "bool"},
        ],
    },
    {
        "seccion": "tributario",
        "titulo": "Régimen tributario admitido",
        "campos": [
            {"clave": "simple", "etiqueta": "Régimen Simple", "tipo": "bool"},
            {"clave": "ordinario", "etiqueta": "Régimen Ordinario", "tipo": "bool"},
            {"clave": "no_resp", "etiqueta": "No responsable de IVA", "tipo": "bool"},
        ],
    },
    {
        "seccion": "retenciones",
        "titulo": "Retenciones que el cliente puede declarar",
        "campos": [
            {
                "clave": "retenedor_permitido",
                "etiqueta": "Puede ser agente retenedor",
                "tipo": "bool",
                "ayuda": "Inactivo: no se admite marcar al cliente como retenedor.",
            },
            {
                "clave": "retefuente_max_pct",
                "etiqueta": "Tarifa máxima de retención en la fuente",
                "tipo": "pct",
                "ayuda": "0 = el cliente no declara este tipo de retención.",
            },
            {
                "clave": "reteica_max_pct",
                "etiqueta": "Tarifa máxima de ReteICA",
                "tipo": "pct",
            },
            {
                "clave": "reteiva_max_pct",
                "etiqueta": "Tarifa máxima de ReteIVA",
                "tipo": "pct",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100)}


def parametros_defecto(ambito: str | None = None) -> dict:
    """El comportamiento de siempre: nada obligatorio, todo admitido. La persona juridica exige
    representante legal (regla previa a las plantillas)."""
    return {
        "requisitos": {
            "nombre_comercial": False,
            "email": False,
            "telefono": False,
            "direccion": False,
            "ciudad": False,
            "departamento": False,
            "representante_legal": ambito == "JURIDICA",
            "contacto_comercial": False,
            "cuenta_bancaria": False,
        },
        "documento": {"cc": True, "ce": True, "nit": True, "pa": True},
        "tributario": {"simple": True, "ordinario": True, "no_resp": True},
        "retenciones": {
            "retenedor_permitido": True,
            "retefuente_max_pct": 100,
            "reteica_max_pct": 100,
            "reteiva_max_pct": 100,
        },
    }


def _campos_por_seccion() -> dict:
    return {s["seccion"]: {c["clave"]: c for c in s["campos"]} for s in ESQUEMA}


def validar_parametros(parametros, ambito: str | None = None) -> dict:
    """Valida y completa con los valores por defecto. Rechaza secciones, claves, tipos o rangos
    invalidos (ValidationError con la ruta del campo). Devuelve el JSON completo y normalizado."""
    if parametros in (None, ""):
        parametros = {}
    if not isinstance(parametros, dict):
        raise ValidationError({"parametros": "Debe ser un objeto con las secciones de reglas."})
    definicion = _campos_por_seccion()
    resultado = parametros_defecto(ambito)
    errores = {}
    for seccion, valores in parametros.items():
        if seccion not in definicion:
            errores[seccion] = "Sección desconocida."
            continue
        if not isinstance(valores, dict):
            errores[seccion] = "Debe ser un objeto."
            continue
        for clave, valor in valores.items():
            ruta = f"{seccion}.{clave}"
            campo = definicion[seccion].get(clave)
            if campo is None:
                errores[ruta] = "Parámetro desconocido."
            elif campo["tipo"] == "bool":
                if isinstance(valor, bool):
                    resultado[seccion][clave] = valor
                else:
                    errores[ruta] = "Debe ser verdadero o falso."
            else:
                if isinstance(valor, bool) or not isinstance(valor, (int, float, str)):
                    errores[ruta] = "Debe ser un número."
                    continue
                try:
                    numero = float(Decimal(str(valor)))
                except Exception:
                    errores[ruta] = "Debe ser un número."
                    continue
                bajo, alto = _LIMITES[campo["tipo"]]
                if not bajo <= numero <= alto:
                    errores[ruta] = f"Debe estar entre {bajo} y {alto}."
                else:
                    resultado[seccion][clave] = int(numero) if numero == int(numero) else numero
    if errores:
        raise ValidationError({"parametros": errores})
    return resultado


class ReglasCliente:
    """Reglas aplicables a un cliente (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None, ambito: str | None = None):
        self.datos = validar_parametros(parametros, ambito)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
