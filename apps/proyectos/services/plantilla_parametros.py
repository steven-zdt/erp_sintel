"""
Parametros de gobernanza de las plantillas de proyecto (reglas por tipo de servicio editables desde
la UI).

Cada tipo de servicio (proyecto integral, instalacion, mantenimiento, supervision, consultoria) tiene
su plantilla vigente: que debe traer el proyecto para registrarse, los limites de su contrato y lo
que se exige para avanzar de fase. Los valores por defecto son EXACTAMENTE el comportamiento previo
(nada obligatorio, sin topes), asi que sin plantilla el proyecto no cambia. Una plantilla guarda solo
un JSON con estos nombres.

`ESQUEMA` describe cada campo (etiqueta, unidad, ayuda): la UI arma el formulario a partir de el,
asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.proyectos.choices.ambito_plantilla import AMBITOS_PLANTILLA_PROYECTO

CODIGOS_AMBITO = tuple(codigo for codigo, _ in AMBITOS_PLANTILLA_PROYECTO)

# tipo: "pct" (porcentaje, 0-100), "pesos", "dias", "bool".
ESQUEMA = [
    {
        "seccion": "requisitos",
        "titulo": "Qué debe traer el proyecto para registrarse",
        "campos": [
            {
                "clave": "cliente",
                "etiqueta": "Cliente",
                "tipo": "bool",
                "ayuda": "El proyecto debe estar asociado a un cliente.",
            },
            {
                "clave": "descripcion",
                "etiqueta": "Descripción",
                "tipo": "bool",
                "ayuda": "Alcance o descripción del proyecto.",
            },
            {
                "clave": "valor_contrato",
                "etiqueta": "Valor del contrato",
                "tipo": "bool",
                "ayuda": "Valor del contrato proyectado mayor a cero.",
            },
            {
                "clave": "fecha_inicio",
                "etiqueta": "Fecha de inicio",
                "tipo": "bool",
                "ayuda": "Fecha prevista de inicio.",
            },
            {
                "clave": "fecha_fin_estimada",
                "etiqueta": "Fecha de fin estimada",
                "tipo": "bool",
                "ayuda": "Fecha prevista de terminación.",
            },
            {
                "clave": "sede",
                "etiqueta": "Sede",
                "tipo": "bool",
                "ayuda": "Sede donde se ejecuta el proyecto.",
            },
        ],
    },
    {
        "seccion": "contrato",
        "titulo": "Límites del contrato",
        "campos": [
            {
                "clave": "valor_minimo",
                "etiqueta": "Valor mínimo del contrato",
                "tipo": "pesos",
                "ayuda": "Un contrato por debajo se rechaza. 0 = sin mínimo.",
            },
            {
                "clave": "valor_maximo",
                "etiqueta": "Valor máximo del contrato",
                "tipo": "pesos",
                "ayuda": "Un contrato por encima se rechaza. 0 = sin tope.",
            },
            {
                "clave": "duracion_maxima_dias",
                "etiqueta": "Duración máxima",
                "tipo": "dias",
                "ayuda": "Días entre el inicio y el fin estimado. 0 = sin tope.",
            },
        ],
    },
    {
        "seccion": "fases",
        "titulo": "Qué se exige para avanzar de fase",
        "campos": [
            {
                "clave": "planeacion_exige_supervisor",
                "etiqueta": "Supervisor para pasar a Planeación",
                "tipo": "bool",
                "ayuda": "Se suma a la aprobación del Inicio.",
            },
            {
                "clave": "planeacion_exige_proveedor",
                "etiqueta": "Contratista / proveedor para pasar a Planeación",
                "tipo": "bool",
                "ayuda": "Se suma a la aprobación del Inicio.",
            },
            {
                "clave": "planeacion_exige_cotizacion",
                "etiqueta": "Cotización vinculada para pasar a Planeación",
                "tipo": "bool",
                "ayuda": "El proyecto debe tener su cotización aprobada vinculada.",
            },
            {
                "clave": "planeacion_exige_visita_acta",
                "etiqueta": "Visita técnica y acta de preinstalación para pasar a Ejecución",
                "tipo": "bool",
                "ayuda": "Visita realizada, diferencias aprobadas y acta aprobada. Se suma al checklist SST.",
            },
            {
                "clave": "planeacion_exige_diseno",
                "etiqueta": "Diseño de instalación para pasar a Ejecución",
                "tipo": "bool",
                "ayuda": "Al menos una zona con sus puntos de instalación. Se suma al checklist SST.",
            },
            {
                "clave": "ejecucion_margen_minimo_pct",
                "etiqueta": "Margen planeado mínimo para pasar a Ejecución",
                "tipo": "pct",
                "ayuda": "Utilidad planeada sobre el valor del contrato. 0 = sin control.",
            },
            {
                "clave": "cierre_avance_minimo_pct",
                "etiqueta": "Avance mínimo para pasar a Cierre",
                "tipo": "pct",
                "ayuda": "Porcentaje de avance de la ejecución. 0 = sin control (rige el gate de cierre).",
            },
        ],
    },
]

_LIMITES = {"pct": (0, 100), "pesos": (0, 1_000_000_000_000), "dias": (0, 3650)}


def parametros_defecto() -> dict:
    """El comportamiento de siempre: nada obligatorio y sin topes."""
    return {
        "requisitos": {
            "cliente": False,
            "descripcion": False,
            "valor_contrato": False,
            "fecha_inicio": False,
            "fecha_fin_estimada": False,
            "sede": False,
        },
        "contrato": {"valor_minimo": 0, "valor_maximo": 0, "duracion_maxima_dias": 0},
        "fases": {
            "planeacion_exige_supervisor": False,
            "planeacion_exige_proveedor": False,
            "planeacion_exige_cotizacion": False,
            "planeacion_exige_visita_acta": True,
            "planeacion_exige_diseno": True,
            "ejecucion_margen_minimo_pct": 0,
            "cierre_avance_minimo_pct": 0,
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


class ReglasProyecto:
    """Reglas aplicables a un proyecto (las de una plantilla o las por defecto) con lectores tipados."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])
