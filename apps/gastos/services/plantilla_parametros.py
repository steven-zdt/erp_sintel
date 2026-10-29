"""
Parametros de gobernanza de las plantillas de gasto (reglas por tipo de gasto editables desde la UI).

Cada tipo de gasto (`categoria_contable`) tiene su plantilla vigente: que debe traer el documento
para poder registrarse, que impuestos admite y cuales retenciones se practican. Los valores por
defecto son EXACTAMENTE el comportamiento previo (nada obligatorio, IVA y retenciones del tercero),
asi que sin plantilla el gasto no cambia. Una plantilla guarda solo un JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, limites, ayuda): la UI arma el formulario a partir
de el, asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.gastos.choices.ambito_plantilla import AMBITOS_PLANTILLA_GASTO

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_GASTO)

# tipo: "pct" (porcentaje, 0-100), "pesos", "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer el gasto para registrarse",
        "campos": [
            {
                "clave": "numero_documento_proveedor",
                "etiqueta": "Número del documento del proveedor",
                "tipo": "bool",
                "ayuda": "Factura o documento de referencia del proveedor.",
            },
            {"clave": "descripcion", "etiqueta": "Descripción del gasto", "tipo": "bool"},
            {"clave": "proyecto", "etiqueta": "Proyecto asociado", "tipo": "bool"},
            {
                "clave": "movimiento_inventario",
                "etiqueta": "Movimiento de inventario vinculado",
                "tipo": "bool",
                "ayuda": "Para gastos que ingresan bienes al Kardex.",
            },
        ],
    },
    {
        "seccion": "impuestos",
        "titulo": "IVA y retenciones",
        "campos": [
            {
                "clave": "iva_permitido",
                "etiqueta": "Admite IVA descontable",
                "tipo": "bool",
                "ayuda": "Inactivo: el gasto se rechaza si trae IVA.",
            },
            {
                "clave": "iva_max_pct",
                "etiqueta": "IVA máximo sobre el subtotal",
                "tipo": "pct",
                "ayuda": "19 = no puede superar el 19 % del subtotal. 100 = sin tope.",
            },
            {
                "clave": "retefuente_aplica",
                "etiqueta": "Se practica retención en la fuente",
                "tipo": "bool",
                "ayuda": "Inactivo: no se retiene aunque el proveedor la tenga configurada.",
            },
            {
                "clave": "retefuente_base_minima",
                "etiqueta": "Base mínima de retención en la fuente",
                "tipo": "pesos",
                "ayuda": "Bajo este subtotal no se retiene. 0 = sin base mínima.",
            },
            {
                "clave": "reteica_aplica",
                "etiqueta": "Se practica ReteICA",
                "tipo": "bool",
            },
            {
                "clave": "reteica_base_minima",
                "etiqueta": "Base mínima de ReteICA",
                "tipo": "pesos",
            },
            {
                "clave": "reteiva_aplica",
                "etiqueta": "Se practica ReteIVA",
                "tipo": "bool",
            },
        ],
    },
    {
        "seccion": "limites",
        "titulo": "Límites",
        "campos": [
            {
                "clave": "monto_maximo",
                "etiqueta": "Subtotal máximo por documento",
                "tipo": "pesos",
                "ayuda": "Un gasto por encima se rechaza. 0 = sin tope.",
            },
            {
                "clave": "facturable_permitido",
                "etiqueta": "Puede marcarse como facturable al cliente",
                "tipo": "bool",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100), "pesos": (0, 1_000_000_000_000)}


def parametros_defecto() -> dict:
    """El comportamiento de siempre: nada obligatorio, IVA y retenciones segun el tercero."""
    return {
        "requisitos": {
            "numero_documento_proveedor": False,
            "descripcion": False,
            "proyecto": False,
            "movimiento_inventario": False,
        },
        "impuestos": {
            "iva_permitido": True,
            "iva_max_pct": 100,
            "retefuente_aplica": True,
            "retefuente_base_minima": 0,
            "reteica_aplica": True,
            "reteica_base_minima": 0,
            "reteiva_aplica": True,
        },
        "limites": {"monto_maximo": 0, "facturable_permitido": True},
    }


def _campos_por_seccion() -> dict:
    return {s["seccion"]: {c["clave"]: c for c in s["campos"]} for s in ESQUEMA}


def validar_parametros(parametros) -> dict:
    """Valida y completa con los valores por defecto. Rechaza secciones, claves, tipos o rangos
    invalidos (ValidationError con la ruta del campo). Devuelve el JSON completo y normalizado."""
    if parametros in (None, ""):
        parametros = {}
    if not isinstance(parametros, dict):
        raise ValidationError({"parametros": "Debe ser un objeto con las secciones de reglas."})
    definicion = _campos_por_seccion()
    resultado = parametros_defecto()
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


class ReglasGasto:
    """Reglas aplicables a un gasto (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
