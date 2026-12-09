"""
Parametros de gobernanza de las plantillas de compras (reglas de calculo, retenciones y limites que
heredan la Solicitud de Compra y la Orden de Compra desde su plantilla).

La plantilla de compras tambien numera (prefijo, rango, consecutivo); aqui viven solo las reglas
editables en JSON. Los valores por defecto reproducen el comportamiento previo (IVA por linea, sin
descuento ni retenciones, sin topes): una plantilla sin `parametros` no cambia ningun calculo.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.core.tipos_suministro import TIPOS_SUMINISTRO

# tipo: "pct" (porcentaje, 0-100), "pesos", "bool", "lista" (varias de `opciones`).
ESQUEMA = [
    {
        "seccion": "calculo",
        "titulo": "Cálculo de impuestos y descuentos",
        "campos": [
            {
                "clave": "iva_defecto_pct",
                "etiqueta": "IVA por defecto de las líneas",
                "tipo": "pct",
                "ayuda": "Se aplica a la línea que no trae su propio IVA. 0 = sin IVA por defecto.",
            },
            {
                "clave": "iva_permitido",
                "etiqueta": "Admite IVA",
                "tipo": "bool",
                "ayuda": "Inactivo: el documento se rechaza si alguna línea trae IVA.",
            },
            {"clave": "descuento_permitido", "etiqueta": "Admite descuento", "tipo": "bool"},
            {
                "clave": "descuento_defecto_pct",
                "etiqueta": "Descuento por defecto",
                "tipo": "pct",
                "ayuda": "% sobre el subtotal cuando el documento no trae descuento.",
            },
            {
                "clave": "descuento_max_pct",
                "etiqueta": "Descuento máximo",
                "tipo": "pct",
                "ayuda": "% máximo del subtotal. 100 = sin tope.",
            },
        ],
    },
    {
        "seccion": "retenciones",
        "titulo": "Retenciones por defecto",
        "campos": [
            {
                "clave": "retefuente_pct",
                "etiqueta": "Retención en la fuente",
                "tipo": "pct",
                "ayuda": "Sobre la base (subtotal − descuento). 0 = no se retiene.",
            },
            {
                "clave": "retefuente_base_minima",
                "etiqueta": "Base mínima de retención en la fuente",
                "tipo": "pesos",
                "ayuda": "Bajo esta base no se retiene. 0 = sin base mínima.",
            },
            {"clave": "reteica_pct", "etiqueta": "ReteICA", "tipo": "pct"},
            {
                "clave": "reteiva_pct",
                "etiqueta": "ReteIVA",
                "tipo": "pct",
                "ayuda": "Sobre el IVA del documento.",
            },
        ],
    },
    {
        "seccion": "reglas",
        "titulo": "Reglas del documento",
        "campos": [
            {
                "clave": "monto_maximo",
                "etiqueta": "Total máximo por documento",
                "tipo": "pesos",
                "ayuda": "Un documento por encima se rechaza. 0 = sin tope.",
            },
            {
                "clave": "tope_aprobacion_automatica",
                "etiqueta": "Aprobación automática hasta (requisiciones)",
                "tipo": "pesos",
                "ayuda": "La solicitud de compra de un operador hasta este total se aprueba sola. 0 = sin tope.",
            },
            {
                "clave": "categorias_permitidas",
                "etiqueta": "Categorías que se aprueban solas (requisiciones)",
                "tipo": "lista",
                "opciones": [{"valor": v, "etiqueta": e} for v, e in TIPOS_SUMINISTRO],
                "ayuda": "Con líneas de otra categoría la aprueba un administrador. Ninguna = todas.",
            },
            {
                "clave": "controlar_valor_cotizacion",
                "etiqueta": "Comparar con la cotización (requisiciones)",
                "tipo": "bool",
                "ayuda": "Si supera la cotización vinculada, o no hay con qué comparar, la aprueba un administrador.",
            },
            {
                "clave": "tolerancia_sobrecosto_pct",
                "etiqueta": "Sobrecosto tolerado sobre la cotización",
                "tipo": "pct",
                "ayuda": "Solo se usa si se compara con la cotización. 0 = no puede superarla.",
            },
            {"clave": "proyecto_obligatorio", "etiqueta": "Exige proyecto", "tipo": "bool"},
            {
                "clave": "cotizacion_obligatoria",
                "etiqueta": "Exige cotización para aprobar (requisiciones)",
                "tipo": "bool",
                "ayuda": "No aplica a lo que crea un administrador.",
            },
            {
                "clave": "justificacion_obligatoria",
                "etiqueta": "Exige justificación (requisiciones)",
                "tipo": "bool",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100), "pesos": (0, 1_000_000_000_000)}


def parametros_defecto() -> dict:
    """El comportamiento de siempre: IVA por linea, sin descuento ni retenciones, sin topes."""
    return {
        "calculo": {
            "iva_defecto_pct": 0,
            "iva_permitido": True,
            "descuento_permitido": True,
            "descuento_defecto_pct": 0,
            "descuento_max_pct": 100,
        },
        "retenciones": {
            "retefuente_pct": 0,
            "retefuente_base_minima": 0,
            "reteica_pct": 0,
            "reteiva_pct": 0,
        },
        "reglas": {
            "monto_maximo": 0,
            "tope_aprobacion_automatica": 0,
            "categorias_permitidas": [],
            "controlar_valor_cotizacion": False,
            "tolerancia_sobrecosto_pct": 0,
            "proyecto_obligatorio": False,
            "cotizacion_obligatoria": False,
            "justificacion_obligatoria": False,
        },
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
            elif campo["tipo"] == "lista":
                permitidos = [o["valor"] for o in campo["opciones"]]
                if isinstance(valor, list) and all(v in permitidos for v in valor):
                    resultado[seccion][clave] = [v for v in permitidos if v in valor]
                else:
                    errores[ruta] = f"Debe ser una lista con valores de: {', '.join(permitidos)}."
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


class ReglasCompra:
    """Reglas aplicables a un documento de compras (las de una plantilla o las por defecto)."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])

    def lista(self, seccion: str, clave: str) -> list:
        return list(self.datos[seccion][clave])
