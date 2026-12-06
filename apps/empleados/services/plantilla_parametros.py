"""
Parametros normativos de las plantillas de liquidacion (reglas laborales editables desde la UI).

Los valores por defecto son EXACTAMENTE los que antes estaban fijos en el codigo (Ley 100/1993,
Ley 789/2002, CST...), asi que sin plantilla el calculo no cambia. Una plantilla guarda solo un
JSON con estos mismos nombres: cuando cambia la ley se edita la plantilla, no el codigo.

`ESQUEMA` describe cada campo (etiqueta, unidad, limites, ayuda): la UI arma el formulario a partir
de el, asi agregar un parametro nuevo no exige tocar HTML ni JS.
"""

import logging
from datetime import date
from decimal import Decimal

from django.conf import settings
from rest_framework.exceptions import ValidationError

logger = logging.getLogger("empleados")

AMBITOS = ("GENERAL", "INDEF", "FIJO", "OBRA", "PRESTACION")

# tipo: "pct" (porcentaje, 0-100), "factor" (multiplicador), "dias", "pesos", "bool".
ESQUEMA = [
    {
        "seccion": "general",
        "titulo": "Variables generales",
        "campos": [
            {
                "clave": "smlmv",
                "etiqueta": "Salario mínimo (SMMLV)",
                "tipo": "pesos",
                "min": 1,
                "ayuda": "Base de los aportes (IBC) y umbral de la indemnización.",
            },
            {
                "clave": "dias_mes",
                "etiqueta": "Días del mes comercial",
                "tipo": "dias",
                "min": 1,
                "max": 31,
                "ayuda": "Convierte el salario mensual a diario (base 30).",
            },
            {
                "clave": "febrero_30",
                "etiqueta": "Contar febrero como mes de 30 días",
                "tipo": "bool",
                "ayuda": "Práctica del Ministerio del Trabajo: si el contrato empieza o termina el último día de febrero, ese día cuenta como 30.",
            },
            {
                "clave": "auxilio_dias_pendientes",
                "etiqueta": "Pagar auxilio de transporte en los días de salario pendientes",
                "tipo": "bool",
                "ayuda": "El auxilio se debe por los días trabajados (Ley 15 de 1959). Solo aplica si el contrato lo tiene.",
            },
            {
                "clave": "horas_mes",
                "etiqueta": "Horas de la jornada mensual",
                "tipo": "dias",
                "min": 1,
                "max": 400,
                "ayuda": "Tope de horas trabajadas en un mes (Ley 2101/2021).",
            },
        ],
    },
    {
        "seccion": "naturaleza",
        "titulo": "Naturaleza del contrato (qué causa y cómo se paga)",
        "campos": [
            {"clave": "prima", "etiqueta": "Causa prima de servicios", "tipo": "bool"},
            {"clave": "cesantias", "etiqueta": "Causa cesantías e intereses", "tipo": "bool"},
            {"clave": "vacaciones", "etiqueta": "Causa vacaciones", "tipo": "bool"},
            {
                "clave": "auxilio_transporte",
                "etiqueta": "Paga auxilio de transporte",
                "tipo": "bool",
            },
            {
                "clave": "recargos_extras",
                "etiqueta": "Paga horas extra y recargos",
                "tipo": "bool",
            },
            {
                "clave": "indemnizacion",
                "etiqueta": "Causa indemnización por despido sin justa causa",
                "tipo": "bool",
            },
            {
                "clave": "pila_empleador",
                "etiqueta": "La empresa liquida y paga la seguridad social (PILA)",
                "tipo": "bool",
                "ayuda": "Activo: se descuenta al empleado y la empresa paga su parte. Inactivo: el contratista paga toda su PILA.",
            },
            {
                "clave": "nomina_electronica",
                "etiqueta": "El pago se transmite como nómina electrónica DIAN",
                "tipo": "bool",
                "ayuda": "Inactivo: no pide resolución DIAN ni consume consecutivos (honorarios).",
            },
        ],
    },
    {
        "seccion": "pila",
        "titulo": "Seguridad social y parafiscales (PILA)",
        "campos": [
            {
                "clave": "salud_empleado_pct",
                "etiqueta": "Salud: aporte del empleado",
                "tipo": "pct",
            },
            {
                "clave": "pension_empleado_pct",
                "etiqueta": "Pensión: aporte del empleado",
                "tipo": "pct",
            },
            {"clave": "eps_patronal_pct", "etiqueta": "Salud: aporte del empleador", "tipo": "pct"},
            {
                "clave": "pension_patronal_pct",
                "etiqueta": "Pensión: aporte del empleador",
                "tipo": "pct",
            },
            {"clave": "caja_pct", "etiqueta": "Caja de compensación", "tipo": "pct"},
            {"clave": "icbf_pct", "etiqueta": "ICBF", "tipo": "pct"},
            {"clave": "sena_pct", "etiqueta": "SENA", "tipo": "pct"},
            {"clave": "arl_riesgo_I", "etiqueta": "ARL riesgo I", "tipo": "pct"},
            {"clave": "arl_riesgo_II", "etiqueta": "ARL riesgo II", "tipo": "pct"},
            {"clave": "arl_riesgo_III", "etiqueta": "ARL riesgo III", "tipo": "pct"},
            {"clave": "arl_riesgo_IV", "etiqueta": "ARL riesgo IV", "tipo": "pct"},
            {"clave": "arl_riesgo_V", "etiqueta": "ARL riesgo V", "tipo": "pct"},
        ],
    },
    {
        "seccion": "recargos",
        "titulo": "Horas extra y recargos",
        "campos": [
            {
                "clave": "he_diurna",
                "etiqueta": "Hora extra diurna",
                "tipo": "factor",
                "ayuda": "1,25 = pago +25 %.",
            },
            {"clave": "he_nocturna", "etiqueta": "Hora extra nocturna", "tipo": "factor"},
            {"clave": "rec_nocturno", "etiqueta": "Recargo nocturno", "tipo": "factor"},
            {"clave": "rec_festivo", "etiqueta": "Recargo festivo", "tipo": "factor"},
        ],
    },
    {
        "seccion": "cesantias",
        "titulo": "Cesantías e intereses",
        "campos": [
            {
                "clave": "dias_anio",
                "etiqueta": "Días del año de la fórmula",
                "tipo": "dias",
                "min": 1,
                "max": 400,
            },
            {
                "clave": "intereses_pct_anual",
                "etiqueta": "Intereses sobre cesantías (anual)",
                "tipo": "pct",
            },
            {
                "clave": "incluir_auxilio",
                "etiqueta": "¿Incluir auxilio de transporte en la base?",
                "tipo": "bool",
            },
            {
                "clave": "incluir_variable",
                "etiqueta": "¿Incluir el promedio de salario variable?",
                "tipo": "bool",
            },
        ],
    },
    {
        "seccion": "prima",
        "titulo": "Prima de servicios",
        "campos": [
            {
                "clave": "dias_anio",
                "etiqueta": "Días del año de la fórmula",
                "tipo": "dias",
                "min": 1,
                "max": 400,
            },
            {
                "clave": "incluir_auxilio",
                "etiqueta": "¿Incluir auxilio de transporte en la base?",
                "tipo": "bool",
            },
            {
                "clave": "incluir_variable",
                "etiqueta": "¿Incluir el promedio de salario variable?",
                "tipo": "bool",
            },
            {
                "clave": "descontar_no_remunerados",
                "etiqueta": "¿Descontar los días de licencia no remunerada o suspensión?",
                "tipo": "bool",
                "ayuda": "Esos días no cuentan para la prima. Los días a descontar se escriben al calcular.",
            },
            {
                "clave": "extralegal_dias",
                "etiqueta": "Prima extralegal: días de salario adicionales por semestre",
                "tipo": "dias",
                "min": 0,
                "max": 60,
                "ayuda": "0 = sin prima extralegal. Se paga además de la legal (15 días por semestre).",
            },
            {
                "clave": "extralegal_pct",
                "etiqueta": "Prima extralegal: % adicional sobre la prima legal",
                "tipo": "pct",
                "ayuda": "0 = ninguno. Se puede combinar con los días adicionales.",
            },
            {
                "clave": "extralegal_valor",
                "etiqueta": "Prima extralegal: valor fijo por liquidación",
                "tipo": "pesos",
                "ayuda": "0 = ninguno. Un valor fijo que la empresa reconoce adicional a la legal.",
            },
        ],
    },
    {
        "seccion": "vacaciones",
        "titulo": "Vacaciones",
        "campos": [
            {
                "clave": "dias_habiles_anio",
                "etiqueta": "Días de vacaciones por año",
                "tipo": "dias",
                "min": 0,
                "max": 60,
            },
            {
                "clave": "dias_anio",
                "etiqueta": "Días del año de la fórmula",
                "tipo": "dias",
                "min": 1,
                "max": 400,
            },
            {
                "clave": "incluir_auxilio",
                "etiqueta": "¿Incluir auxilio de transporte en la base?",
                "tipo": "bool",
            },
            {
                "clave": "incluir_variable",
                "etiqueta": "¿Incluir el promedio de salario variable?",
                "tipo": "bool",
            },
            {
                "clave": "tomados_en_habiles",
                "etiqueta": "Los días tomados se registran como días hábiles de vacaciones",
                "tipo": "bool",
                "ayuda": "Sí (CST art. 186): 15 días hábiles tomados equivalen a un año de trabajo. No: se restan tal cual de los días trabajados.",
            },
        ],
    },
    {
        "seccion": "indemnizacion",
        "titulo": "Indemnización por despido sin justa causa",
        "campos": [
            {
                "clave": "umbral_smlmv",
                "etiqueta": "Umbral de salario (en SMMLV)",
                "tipo": "factor",
                "min": 0,
            },
            {
                "clave": "indef_menor_dias_base",
                "etiqueta": "Indefinido bajo el umbral: días del primer año",
                "tipo": "dias",
                "min": 0,
                "max": 365,
            },
            {
                "clave": "indef_menor_dias_adicional",
                "etiqueta": "Indefinido bajo el umbral: días por año adicional",
                "tipo": "dias",
                "min": 0,
                "max": 365,
            },
            {
                "clave": "indef_mayor_dias_base",
                "etiqueta": "Indefinido sobre el umbral: días del primer año",
                "tipo": "dias",
                "min": 0,
                "max": 365,
            },
            {
                "clave": "indef_mayor_dias_adicional",
                "etiqueta": "Indefinido sobre el umbral: días por año adicional",
                "tipo": "dias",
                "min": 0,
                "max": 365,
            },
            {
                "clave": "obra_minimo_dias",
                "etiqueta": "Obra o labor: mínimo de días",
                "tipo": "dias",
                "min": 0,
                "max": 365,
            },
        ],
    },
]

_LIMITES = {
    "pct": (0, 100),
    "factor": (0, 10),
    "dias": (0, 400),
    "pesos": (0, 1_000_000_000),
}


# Lo que causa un contrato laboral (CST). La prestacion de servicios es un contrato civil: honorarios
# sin prestaciones ni indemnizacion, con la seguridad social a cargo del contratista.
NATURALEZA_LABORAL = {
    "prima": True,
    "cesantias": True,
    "vacaciones": True,
    "auxilio_transporte": True,
    "recargos_extras": True,
    "indemnizacion": True,
    "pila_empleador": True,
    "nomina_electronica": True,
}
NATURALEZA_POR_TIPO = {"PRESTACION": {clave: False for clave in NATURALEZA_LABORAL}}


def _advertir_si_smlmv_desactualizado() -> None:
    """
    Etapa 7 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): SMLMV_VIGENTE
    es un unico valor sin tabla versionada por año y sin alerta si queda desactualizado.
    No se inventa aqui una tabla de valores historicos reales (eso es trabajo del contador,
    sección 19.1 del plan maestro) -- solo se compara el año de SMLMV_VIGENTE_ACTUALIZADO
    (cuando el admin confirmo el valor por ultima vez) contra el año actual, y se deja un
    WARNING en el log si no coinciden o si nunca se confirmo. Nunca bloquea: una plantilla
    nueva se sigue creando con el valor que haya en `settings`.
    """
    actualizado = getattr(settings, "SMLMV_VIGENTE_ACTUALIZADO", "") or ""
    anio_actual = date.today().year
    if not actualizado:
        logger.warning(
            "SMLMV_VIGENTE=%s nunca se confirmo (SMLMV_VIGENTE_ACTUALIZADO vacio) -- "
            "verificar que sigue vigente antes de usarlo en una plantilla nueva.",
            settings.SMLMV_VIGENTE,
        )
        return
    try:
        anio_confirmado = date.fromisoformat(actualizado[:10]).year
    except ValueError:
        logger.warning(
            "SMLMV_VIGENTE_ACTUALIZADO=%r no es una fecha AAAA-MM-DD valida.", actualizado
        )
        return
    if anio_confirmado != anio_actual:
        logger.warning(
            "SMLMV_VIGENTE=%s se confirmo en %s, no en %s -- verificar si sigue vigente "
            "antes de usarlo en una plantilla nueva.",
            settings.SMLMV_VIGENTE,
            anio_confirmado,
            anio_actual,
        )


def parametros_defecto() -> dict:
    """Los valores que antes estaban fijos en el codigo (el SMMLV sale de `settings`)."""
    _advertir_si_smlmv_desactualizado()
    return {
        "general": {
            "smlmv": float(Decimal(str(settings.SMLMV_VIGENTE))),
            "dias_mes": 30,
            "febrero_30": True,
            "auxilio_dias_pendientes": True,
            "horas_mes": 200,
        },
        "naturaleza": dict(NATURALEZA_LABORAL),
        "pila": {
            "salud_empleado_pct": 4,
            "pension_empleado_pct": 4,
            "eps_patronal_pct": 8.5,
            "pension_patronal_pct": 12,
            "caja_pct": 4,
            "icbf_pct": 3,
            "sena_pct": 2,
            "arl_riesgo_I": 0.522,
            "arl_riesgo_II": 1.044,
            "arl_riesgo_III": 2.436,
            "arl_riesgo_IV": 4.35,
            "arl_riesgo_V": 6.96,
        },
        "recargos": {
            "he_diurna": 1.25,
            "he_nocturna": 1.75,
            "rec_nocturno": 0.35,
            "rec_festivo": 1.75,
        },
        "cesantias": {
            "dias_anio": 360,
            "intereses_pct_anual": 12,
            "incluir_auxilio": True,
            "incluir_variable": True,
        },
        "prima": {
            "dias_anio": 360,
            "incluir_auxilio": True,
            "incluir_variable": True,
            "descontar_no_remunerados": True,
            "extralegal_dias": 0,
            "extralegal_pct": 0,
            "extralegal_valor": 0,
        },
        "vacaciones": {
            "dias_habiles_anio": 15,
            "dias_anio": 360,
            "incluir_auxilio": False,
            "incluir_variable": False,
            "tomados_en_habiles": True,
        },
        "indemnizacion": {
            "umbral_smlmv": 10,
            "indef_menor_dias_base": 30,
            "indef_menor_dias_adicional": 20,
            "indef_mayor_dias_base": 20,
            "indef_mayor_dias_adicional": 15,
            "obra_minimo_dias": 15,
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
                bajo, alto = campo.get("min", bajo), campo.get("max", alto)
                if not bajo <= numero <= alto:
                    errores[ruta] = f"Debe estar entre {bajo} y {alto}."
                elif campo["tipo"] != "pesos" and campo.get("min", 0) > 0 and numero <= 0:
                    errores[ruta] = "Debe ser mayor que cero."
                else:
                    resultado[seccion][clave] = int(numero) if numero == int(numero) else numero
    if errores:
        raise ValidationError({"parametros": errores})
    return resultado


class ParametrosNormativos:
    """Reglas aplicables a un calculo (las de una plantilla o las por defecto) con lectores Decimal."""

    def __init__(self, parametros: dict | None = None):
        self.datos = validar_parametros(parametros)

    @classmethod
    def para_tipo(cls, parametros: dict | None, tipo_contrato: str | None):
        """Reglas de una plantilla que no es del tipo: se les impone la naturaleza del tipo
        (un contrato de prestacion nunca hereda las prestaciones de la plantilla general)."""
        naturaleza = NATURALEZA_POR_TIPO.get(tipo_contrato or "")
        if not naturaleza:
            return cls(parametros)
        parametros = {
            k: dict(v) if isinstance(v, dict) else v for k, v in (parametros or {}).items()
        }
        parametros["naturaleza"] = {**parametros.get("naturaleza", {}), **naturaleza}
        return cls(parametros)

    def dec(self, seccion: str, clave: str) -> Decimal:
        return Decimal(str(self.datos[seccion][clave]))

    def flag(self, seccion: str, clave: str) -> bool:
        return bool(self.datos[seccion][clave])

    def arl(self, nivel: str) -> Decimal:
        """Tarifa ARL del empleador como fraccion (0.00522) para el nivel de riesgo."""
        clave = f"arl_riesgo_{nivel}"
        if clave not in self.datos["pila"]:
            clave = "arl_riesgo_I"
        return self.dec("pila", clave) / 100

    def pct(self, seccion: str, clave: str) -> Decimal:
        """Porcentaje como fraccion (4 -> 0.04)."""
        return self.dec(seccion, clave) / 100
