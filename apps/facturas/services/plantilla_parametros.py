"""
Parametros editables de las plantillas de gobernanza de factura.

Una factura es un documento fiscal que llega de la DIAN (XML) o nace de una venta: sus datos fiscales
no se discuten. Al cargarla, el sistema la **identifica** (factura de venta, de compra, nota credito o
nota debito) y la procesa bajo la plantilla de ese tipo. La plantilla gobierna que se exige para
recibirla (`identificacion`) y su **gestion** dentro del ERP: que se exige al registrar su pago, que
fechas de pago se admiten, cuando se puede anular y si una nota credito por el total la anula.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS. `parametros_defecto()` es el comportamiento
de siempre: sin plantilla (o con una recien sembrada) nada cambia.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.facturas.choices.ambito_plantilla import AMBITOS_PLANTILLA_FACTURA

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_FACTURA)

# tipo: "pct" (porcentaje, 0-100), "pesos", "dias", "cantidad", "bool".
ESQUEMA = [
    {
        "seccion": "identificacion",
        "titulo": "Qué se exige para recibir el documento",
        "campos": [
            {
                "clave": "exige_cufe",
                "etiqueta": "Exigir el CUFE / CUDE",
                "tipo": "bool",
                "ayuda": "Se rechaza el documento que llega sin su código único de la DIAN.",
            },
            {
                "clave": "exige_factura_original",
                "etiqueta": "Exigir la factura original",
                "tipo": "bool",
                "ayuda": (
                    "Una nota débito sin su factura original en el sistema se rechaza. "
                    "La nota crédito siempre la exige."
                ),
            },
            {
                "clave": "admite_documento_ajeno",
                "etiqueta": "Admitir documentos ajenos a la empresa",
                "tipo": "bool",
                "ayuda": (
                    "Cargar un documento donde la empresa no es emisor ni receptor: "
                    "queda en «Revisar», sin naturaleza."
                ),
            },
        ],
    },
    {
        "seccion": "pago",
        "titulo": "Registro del pago",
        "campos": [
            {
                "clave": "exige_fecha_pago",
                "etiqueta": "La fecha de pago es obligatoria",
                "tipo": "bool",
                "ayuda": "Marcar una factura como «Pagada» exige la fecha en que se pagó.",
            },
            {
                "clave": "admite_fecha_futura",
                "etiqueta": "Admitir fecha de pago futura",
                "tipo": "bool",
                "ayuda": "Por defecto una fecha de pago posterior a hoy se rechaza.",
            },
            {
                "clave": "admite_antes_de_emision",
                "etiqueta": "Admitir pago anterior a la emisión",
                "tipo": "bool",
                "ayuda": "Por defecto el pago no puede ser anterior a la fecha de emisión.",
            },
            {
                "clave": "plazo_maximo_dias",
                "etiqueta": "Plazo máximo de pago",
                "tipo": "dias",
                "ayuda": "Días entre la emisión y el pago. 0 = sin tope.",
            },
            {
                "clave": "exige_sede",
                "etiqueta": "Exigir la sede",
                "tipo": "bool",
                "ayuda": "No se registra el pago de una factura sin sede.",
            },
            {
                "clave": "exige_categoria_definida",
                "etiqueta": "Exigir categoría distinta de «Mixto»",
                "tipo": "bool",
                "ayuda": "Obliga a clasificar la factura como productos o servicios antes de pagarla.",
            },
            {
                "clave": "exige_forma_pago",
                "etiqueta": "Exigir la forma de pago",
                "tipo": "bool",
                "ayuda": "No se registra el pago de una factura sin forma de pago.",
            },
        ],
    },
    {
        "seccion": "anulacion",
        "titulo": "Anulación y notas crédito",
        "campos": [
            {
                "clave": "nota_total_anula",
                "etiqueta": "Una nota crédito por el total anula la factura",
                "tipo": "bool",
                "ayuda": "Apagado: la nota se registra pero la factura sigue vigente.",
            },
            {
                "clave": "no_anular_si_pagada",
                "etiqueta": "No anular una factura pagada",
                "tipo": "bool",
                "ayuda": "Una factura «Pagada» solo se anula tras revertir su pago.",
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
    """El comportamiento de siempre: fecha de pago obligatoria y sin futuros ni anteriores a la
    emision, la nota credito total anula, y nada mas se exige."""
    return {
        "identificacion": {
            "exige_cufe": False,
            "exige_factura_original": False,
            "admite_documento_ajeno": False,
        },
        "pago": {
            "exige_fecha_pago": True,
            "admite_fecha_futura": False,
            "admite_antes_de_emision": False,
            "plazo_maximo_dias": 0,
            "exige_sede": False,
            "exige_categoria_definida": False,
            "exige_forma_pago": False,
        },
        "anulacion": {"nota_total_anula": True, "no_anular_si_pagada": False},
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


class ReglasFactura:
    """Reglas aplicables a una factura (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
