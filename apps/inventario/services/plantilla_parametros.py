"""
Parametros de gobernanza de las plantillas de movimiento (reglas por tipo de movimiento del Kardex
editables desde la UI).

Cada tipo de movimiento (compra, ajuste, baja, consumo, mantenimiento de activos...) tiene su
plantilla vigente: que debe traer el movimiento para registrarse, el tope de cantidad y de valor y
como se controla el costo. Los valores por defecto son EXACTAMENTE el comportamiento previo (nada
obligatorio, sin topes), asi que sin plantilla el movimiento no cambia. Una plantilla guarda solo un
JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.inventario.choices.ambito_plantilla import AMBITOS_PLANTILLA_MOVIMIENTO

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_MOVIMIENTO)

# tipo: "pct" (porcentaje, 0-100), "pesos", "cantidad" (unidades), "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer el movimiento para registrarse",
        "campos": [
            {
                "clave": "observaciones",
                "etiqueta": "Observaciones",
                "tipo": "bool",
                "ayuda": "Motivo o detalle del movimiento (útil en ajustes y bajas).",
            },
            {
                "clave": "origen_referencia",
                "etiqueta": "Referencia de origen",
                "tipo": "bool",
                "ayuda": "Documento o referencia que respalda el movimiento.",
            },
        ],
    },
    {
        "seccion": "cantidad",
        "titulo": "Límites de cantidad",
        "campos": [
            {
                "clave": "cantidad_maxima",
                "etiqueta": "Cantidad máxima por movimiento",
                "tipo": "cantidad",
                "ayuda": "Un movimiento por encima se rechaza. 0 = sin tope.",
            },
        ],
    },
    {
        "seccion": "costo",
        "titulo": "Costo y valor",
        "campos": [
            {
                "clave": "costo_obligatorio",
                "etiqueta": "Exige costo unitario",
                "tipo": "bool",
                "ayuda": "El movimiento debe traer un costo unitario mayor a cero.",
            },
            {
                "clave": "variacion_costo_max_pct",
                "etiqueta": "Variación máxima del costo frente al costo promedio",
                "tipo": "pct",
                "ayuda": "Un costo que se aleje más de este % del costo promedio del producto se rechaza. 0 = sin control.",
            },
            {
                "clave": "valor_maximo",
                "etiqueta": "Valor máximo por movimiento",
                "tipo": "pesos",
                "ayuda": "Cantidad × costo. Por encima se rechaza. 0 = sin tope.",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100), "pesos": (0, 1_000_000_000_000), "cantidad": (0, 1_000_000_000)}


def parametros_defecto() -> dict:
    """El comportamiento de siempre: nada obligatorio y sin topes."""
    return {
        "requisitos": {"observaciones": False, "origen_referencia": False},
        "cantidad": {"cantidad_maxima": 0},
        "costo": {"costo_obligatorio": False, "variacion_costo_max_pct": 0, "valor_maximo": 0},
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


class ReglasMovimiento:
    """Reglas aplicables a un movimiento (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
