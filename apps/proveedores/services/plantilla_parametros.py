"""
Parametros de gobernanza de las plantillas de proveedor (reglas por tipo de persona editables desde la UI).

Cada tipo de persona (NATURAL / JURIDICA) tiene su plantilla vigente: que datos debe traer el
proveedor para registrarse, que tipos de documento y regimenes admite y hasta que tarifa de retencion
puede declarar y que plazo de pago se le concede. Los valores por defecto son EXACTAMENTE el comportamiento previo (nada obligatorio,
todo admitido; la persona juridica exige representante legal), asi que sin plantilla el proveedor no
cambia. Una plantilla guarda solo un JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.proveedores.choices.ambito_plantilla import AMBITOS_PLANTILLA_PROVEEDOR

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_PROVEEDOR)

# tipo: "pct" (porcentaje, 0-100), "dias" (0-3650), "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer el proveedor para registrarse",
        "campos": [
            {"clave": "nombre_comercial", "etiqueta": "Nombre comercial", "tipo": "bool"},
            {
                "clave": "email_contacto",
                "etiqueta": "Correo electrónico",
                "tipo": "bool",
                "ayuda": "Correo de contacto del proveedor.",
            },
            {"clave": "telefono_contacto", "etiqueta": "Teléfono", "tipo": "bool"},
            {
                "clave": "tipos_suministro",
                "etiqueta": "Tipo de suministro",
                "tipo": "bool",
                "ayuda": "Qué le compra el ERP: materiales, equipos, mano de obra u otros. Solo se exige al registrar un proveedor nuevo o al cambiar este dato.",
            },
            {"clave": "direccion", "etiqueta": "Dirección", "tipo": "bool"},
            {"clave": "ciudad", "etiqueta": "Ciudad", "tipo": "bool"},
            {"clave": "departamento", "etiqueta": "Departamento", "tipo": "bool"},
            {
                "clave": "actividad_economica_ciiu",
                "etiqueta": "Actividad económica (CIIU)",
                "tipo": "bool",
            },
            {
                "clave": "cuenta_bancaria",
                "etiqueta": "Cuenta bancaria para pagos",
                "tipo": "bool",
                "ayuda": "Banco y número de cuenta.",
            },
            {
                "clave": "representante",
                "etiqueta": "Representante legal con documento",
                "tipo": "bool",
                "ayuda": "Al crear, el representante con número de documento y nombre. La persona natural es su propio representante.",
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
        "titulo": "Retenciones que el proveedor puede declarar",
        "campos": [
            {
                "clave": "retenedor_permitido",
                "etiqueta": "Puede ser agente retenedor",
                "tipo": "bool",
                "ayuda": "Inactivo: no se admite marcar al proveedor como retenedor.",
            },
            {
                "clave": "retefuente_max_pct",
                "etiqueta": "Tarifa máxima de retención en la fuente",
                "tipo": "pct",
                "ayuda": "0 = el proveedor no declara este tipo de retención.",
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
    {
        "seccion": "comercial",
        "titulo": "Condiciones comerciales",
        "campos": [
            {
                "clave": "plazo_pago_max_dias",
                "etiqueta": "Plazo de pago máximo",
                "tipo": "dias",
                "ayuda": "Días de crédito máximos que se aceptan al proveedor. 0 = sin tope.",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100), "dias": (0, 3650)}


def parametros_defecto(ambito: str | None = None) -> dict:
    """El comportamiento de siempre: nada obligatorio, todo admitido. La persona juridica exige
    representante legal (regla previa a las plantillas)."""
    return {
        "requisitos": {
            "nombre_comercial": False,
            "email_contacto": False,
            "telefono_contacto": False,
            "direccion": False,
            "ciudad": False,
            "departamento": False,
            "actividad_economica_ciiu": False,
            "tipos_suministro": True,
            "cuenta_bancaria": False,
            "representante": ambito == "JURIDICA",
        },
        "documento": {"cc": True, "ce": True, "nit": True, "pa": True},
        "tributario": {"simple": True, "ordinario": True, "no_resp": True},
        "retenciones": {
            "retenedor_permitido": True,
            "retefuente_max_pct": 100,
            "reteica_max_pct": 100,
            "reteiva_max_pct": 100,
        },
        "comercial": {"plazo_pago_max_dias": 0},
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


class ReglasProveedor:
    """Reglas aplicables a un proveedor (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None, ambito: str | None = None):
        self.datos = validar_parametros(parametros, ambito)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
