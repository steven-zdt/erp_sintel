"""
Parametros de gobernanza de las plantillas de cotizacion (reglas por tipo de cotizacion editables
desde la UI).

Cada tipo (mixto, productos, servicios) tiene su plantilla vigente: que debe traer la cotizacion,
el IVA y el AIU por defecto y sus topes, la utilidad permitida por item y lo que se exige para
enviarla al cliente. Los valores por defecto son EXACTAMENTE el comportamiento previo (IVA 19 %, AIU
en 0, nada obligatorio, sin topes), asi que sin plantilla la cotizacion no cambia. Una plantilla
guarda solo un JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.cotizaciones.choices.ambito_plantilla import AMBITOS_PLANTILLA_COTIZACION

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_COTIZACION)

# tipo: "pct" (porcentaje, 0-100), "pesos", "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer la cotización",
        "campos": [
            {
                "clave": "cliente_registrado",
                "etiqueta": "Cliente registrado",
                "tipo": "bool",
                "ayuda": "No basta un tercero escrito a mano: debe ser un cliente del sistema.",
            },
            {
                "clave": "sede",
                "etiqueta": "Sede",
                "tipo": "bool",
                "ayuda": "Sede que emite la cotización.",
            },
        ],
    },
    {
        "seccion": "impuestos",
        "titulo": "IVA y AIU",
        "campos": [
            {
                "clave": "iva_defecto_pct",
                "etiqueta": "IVA por defecto",
                "tipo": "pct",
                "ayuda": "Se usa cuando la cotización no trae IVA.",
            },
            {
                "clave": "iva_editable",
                "etiqueta": "Permite cambiar el IVA",
                "tipo": "bool",
                "ayuda": "Si se apaga, el IVA siempre es el de arriba.",
            },
            {
                "clave": "aiu_admin_defecto_pct",
                "etiqueta": "AIU de administración por defecto",
                "tipo": "pct",
                "ayuda": "Porcentaje sobre el subtotal cuando no se indica otro.",
            },
            {
                "clave": "aiu_imprevistos_defecto_pct",
                "etiqueta": "AIU de imprevistos por defecto",
                "tipo": "pct",
                "ayuda": "Porcentaje sobre el subtotal cuando no se indica otro.",
            },
            {
                "clave": "aiu_utilidad_defecto_pct",
                "etiqueta": "AIU de utilidad por defecto",
                "tipo": "pct",
                "ayuda": "Porcentaje sobre el subtotal cuando no se indica otro.",
            },
            {
                "clave": "aiu_maximo_pct",
                "etiqueta": "AIU total máximo",
                "tipo": "pct",
                "ayuda": "Suma de administración, imprevistos y utilidad. 0 = sin tope.",
            },
        ],
    },
    {
        "seccion": "items",
        "titulo": "Utilidad por ítem",
        "campos": [
            {
                "clave": "utilidad_minima_pct",
                "etiqueta": "Utilidad mínima por ítem",
                "tipo": "pct",
                "ayuda": "Un ítem con menos utilidad se rechaza. 0 = sin mínimo.",
            },
            {
                "clave": "utilidad_maxima_pct",
                "etiqueta": "Utilidad máxima por ítem",
                "tipo": "pct",
                "ayuda": "Un ítem con más utilidad se rechaza. 0 = sin tope.",
            },
        ],
    },
    {
        "seccion": "envio",
        "titulo": "Qué se exige para pedir aprobación y enviar",
        "campos": [
            {
                "clave": "exige_items",
                "etiqueta": "Al menos un ítem",
                "tipo": "bool",
                "ayuda": "No se envía una cotización vacía.",
            },
            {
                "clave": "valor_minimo",
                "etiqueta": "Valor mínimo (con impuestos)",
                "tipo": "pesos",
                "ayuda": "Una cotización por debajo no se envía. 0 = sin mínimo.",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100), "pesos": (0, 1_000_000_000_000)}


def parametros_defecto() -> dict:
    """El comportamiento de siempre: IVA 19 %, AIU en 0, nada obligatorio y sin topes."""
    return {
        "requisitos": {"cliente_registrado": False, "sede": False},
        "impuestos": {
            "iva_defecto_pct": 19,
            "iva_editable": True,
            "aiu_admin_defecto_pct": 0,
            "aiu_imprevistos_defecto_pct": 0,
            "aiu_utilidad_defecto_pct": 0,
            "aiu_maximo_pct": 0,
        },
        "items": {"utilidad_minima_pct": 0, "utilidad_maxima_pct": 0},
        "envio": {"exige_items": False, "valor_minimo": 0},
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


class ReglasCotizacion:
    """Reglas aplicables a una cotizacion (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
