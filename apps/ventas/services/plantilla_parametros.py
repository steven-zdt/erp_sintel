"""
Parametros de gobernanza de las plantillas de venta (reglas por tipo de persona del cliente
editables desde la UI).

Cada tipo de persona (natural / juridica) tiene su plantilla vigente: que debe traer la venta, sus
limites de valor, plazo, items e IVA y lo que se exige para vincularle su factura. Los valores por
defecto son EXACTAMENTE el comportamiento previo (nada obligatorio, sin topes), asi que sin plantilla
la venta no cambia. Una plantilla guarda solo un JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.ventas.choices.ambito_plantilla import AMBITOS_PLANTILLA_VENTA

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_VENTA)

# tipo: "pct" (porcentaje, 0-100), "pesos", "dias", "cantidad", "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer la venta para registrarse",
        "campos": [
            {
                "clave": "fecha_vencimiento",
                "etiqueta": "Fecha de vencimiento",
                "tipo": "bool",
                "ayuda": "Fecha límite de pago.",
            },
            {
                "clave": "proyecto",
                "etiqueta": "Proyecto",
                "tipo": "bool",
                "ayuda": "Proyecto al que se imputa la venta.",
            },
            {
                "clave": "observaciones",
                "etiqueta": "Observaciones",
                "tipo": "bool",
                "ayuda": "Nota o condiciones de la venta.",
            },
        ],
    },
    {
        "seccion": "limites",
        "titulo": "Límites de la venta",
        "campos": [
            {
                "clave": "valor_maximo",
                "etiqueta": "Valor máximo (total neto)",
                "tipo": "pesos",
                "ayuda": "Una venta por encima se rechaza. 0 = sin tope.",
            },
            {
                "clave": "plazo_maximo_dias",
                "etiqueta": "Plazo máximo de pago",
                "tipo": "dias",
                "ayuda": "Días entre la emisión y el vencimiento. 0 = sin tope.",
            },
            {
                "clave": "items_maximos",
                "etiqueta": "Máximo de ítems",
                "tipo": "cantidad",
                "ayuda": "0 = sin tope.",
            },
            {
                "clave": "iva_maximo_pct",
                "etiqueta": "IVA máximo por ítem",
                "tipo": "pct",
                "ayuda": "Un ítem con más IVA se rechaza. 0 = sin control.",
            },
        ],
    },
    {
        "seccion": "facturacion",
        "titulo": "Qué se exige para vincular la factura",
        "campos": [
            {
                "clave": "exige_proyecto",
                "etiqueta": "Proyecto",
                "tipo": "bool",
                "ayuda": "No se vincula la factura de una venta sin proyecto.",
            },
            {
                "clave": "exige_fecha_vencimiento",
                "etiqueta": "Fecha de vencimiento",
                "tipo": "bool",
                "ayuda": "No se vincula la factura de una venta sin vencimiento.",
            },
        ],
    },
]

_LIMITES = {
    "pct": (0, 100),
    "pesos": (0, 1_000_000_000_000),
    "dias": (0, 3650),
    "cantidad": (0, 100_000),
}


def parametros_defecto() -> dict:
    """El comportamiento de siempre: nada obligatorio y sin topes."""
    return {
        "requisitos": {"fecha_vencimiento": False, "proyecto": False, "observaciones": False},
        "limites": {
            "valor_maximo": 0,
            "plazo_maximo_dias": 0,
            "items_maximos": 0,
            "iva_maximo_pct": 0,
        },
        "facturacion": {"exige_proyecto": False, "exige_fecha_vencimiento": False},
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


class ReglasVenta:
    """Reglas aplicables a una venta (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
