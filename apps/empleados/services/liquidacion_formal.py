"""
Liquidacion laboral con el formato oficial de SINTEL (hoja "Liquidacion de contrato de trabajo").

Formulas (base comercial 30/360, dias inclusivos):
    cesantias   = total_base / 360 x dias_cesantias
    intereses   = cesantias x dias_intereses x 12 % / 360
    prima       = total_base / 360 x dias_prima
    vacaciones  = sueldo_basico / 720 x dias_vacaciones_pendientes
    pendiente   = sueldo_basico / 30 x dias_salario_pendientes
total_base = sueldo basico + auxilio de transporte + promedio de salario variable.

Los cortes (desde cuando se debe cada prestacion) se pueden dar a mano: es lo normal cuando las
cesantias o la prima de periodos anteriores no se pagaron. Sin ellos se usa el periodo legal
(semestre para la prima, ano calendario para cesantias e intereses) y, en la liquidacion
definitiva, todo el contrato para las vacaciones.
"""

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils.dateparse import parse_date

from apps.core.services.numero_a_letras import monto_a_letras

_Q = Decimal("0.01")
_PESO = Decimal("1")
TASA_INTERESES = Decimal("0.12")
PCT_SALUD = Decimal("4")
PCT_PENSION = Decimal("4")


def _dec(valor) -> Decimal:
    if valor in (None, ""):
        return Decimal("0")
    return valor if isinstance(valor, Decimal) else Decimal(str(valor))


def _fecha(valor) -> date | None:
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return parse_date(str(valor))


def _q(valor: Decimal) -> Decimal:
    return valor.quantize(_Q, rounding=ROUND_HALF_UP)


def dias_360(inicio: date, fin: date) -> int:
    """Dias entre dos fechas en base 30/360, contando ambos extremos."""
    d1 = min(inicio.day, 30)
    d2 = min(fin.day, 30)
    dias = (fin.year - inicio.year) * 360 + (fin.month - inicio.month) * 30 + (d2 - d1) + 1
    return max(0, dias)


# Que conceptos entran en cada tipo de liquidacion. La definitiva (fin de contrato) los liquida todos;
# las parciales (por empleado, mientras sigue vinculado) solo el suyo.
CONCEPTOS_POR_TIPO = {
    "PRIMA_SERVICIOS": {"prima"},
    "CESANTIAS": {"cesantias", "intereses"},
    "VACACIONES": {"vacaciones"},
}
_NOMBRE_CONCEPTO = {
    "PRIMA_SERVICIOS": "la prima de servicios",
    "CESANTIAS": "las cesantías",
    "VACACIONES": "las vacaciones",
}


class LiquidacionFormalService:
    @staticmethod
    def calcular(
        *,
        fecha_inicio: date,
        fecha_terminacion,
        sueldo_basico,
        auxilio_transporte=0,
        promedio_salario_variable=0,
        tipo_liquidacion: str = "LIQUIDACION_DEFINITIVA",
        fecha_corte_prima=None,
        fecha_corte_cesantias=None,
        fecha_corte_vacaciones=None,
        dias_vacaciones_tomadas=0,
        horas_extras=0,
        dias_salario_pendientes=0,
        sanciones_dias=0,
        indemnizacion=0,
        otras_deducciones=0,
        aplicar_deducciones_ss: bool = False,
        cortes_previos: dict | None = None,
    ) -> dict:
        """Calcula la hoja. Devuelve los valores con los nombres de los campos del modelo.

        `cortes_previos` ({"prima"|"cesantias"|"vacaciones": ultima fecha ya liquidada}) evita volver
        a pagar lo que una liquidacion anterior del mismo contrato ya cubrio: el periodo empieza al
        dia siguiente. En las liquidaciones parciales solo cuenta el concepto del tipo; si no queda
        ningun dia por liquidar se rechaza."""
        fin = _fecha(fecha_terminacion)
        if fin is None:
            raise ValueError("La fecha de terminacion es obligatoria.")
        if fin < fecha_inicio:
            raise ValueError(
                "La fecha de terminacion no puede ser anterior al inicio del contrato."
            )

        sueldo = _dec(sueldo_basico)
        auxilio = _dec(auxilio_transporte)
        variable = _dec(promedio_salario_variable)
        total_base = sueldo + auxilio + variable

        # --- cortes de cada prestacion ---
        previos = {k: _fecha(v) for k, v in (cortes_previos or {}).items() if v}

        def desde_previo(clave, base: date) -> date:
            ultimo = previos.get(clave)
            return max(base, ultimo + timedelta(days=1)) if ultimo else base

        semestre = date(fin.year, 1 if fin.month <= 6 else 7, 1)
        corte_prima = _fecha(fecha_corte_prima) or desde_previo(
            "prima", max(fecha_inicio, semestre)
        )
        corte_ces = _fecha(fecha_corte_cesantias) or desde_previo(
            "cesantias", max(fecha_inicio, date(fin.year, 1, 1))
        )
        # Las vacaciones se causan desde el inicio del contrato (o desde la ultima liquidada).
        corte_vac = _fecha(fecha_corte_vacaciones) or desde_previo("vacaciones", fecha_inicio)
        incluidos = CONCEPTOS_POR_TIPO.get(tipo_liquidacion)  # None = liquidacion definitiva
        parcial = incluidos is not None

        def entra(concepto: str) -> bool:
            return not parcial or concepto in incluidos

        explicitos = {
            "prima": fecha_corte_prima,
            "cesantias": fecha_corte_cesantias,
            "vacaciones": fecha_corte_vacaciones,
        }
        cortes = {"prima": corte_prima, "cesantias": corte_ces, "vacaciones": corte_vac}
        for nombre, corte in cortes.items():
            if not entra(nombre):
                continue
            if corte > fin and _fecha(explicitos[nombre]):
                raise ValueError(
                    f"La fecha de corte de {nombre} no puede ser posterior a la terminacion."
                )

        dias_prima = dias_360(corte_prima, fin) if entra("prima") else 0
        dias_ces = dias_360(corte_ces, fin) if entra("cesantias") else 0
        dias_vac = dias_360(corte_vac, fin) if entra("vacaciones") else 0
        if parcial and not (dias_prima or dias_ces or dias_vac):
            ya = {
                "prima": previos.get("prima"),
                "cesantias": previos.get("cesantias"),
                "vacaciones": previos.get("vacaciones"),
            }
            ultimo = next((d for d in ya.values() if d), None)
            raise ValueError(
                f"No hay días por liquidar de {_NOMBRE_CONCEPTO[tipo_liquidacion]}"
                + (f": ya se liquidó hasta el {ultimo:%d-%m-%Y}." if ultimo else ".")
            )
        tomados = _dec(dias_vacaciones_tomadas)
        pendientes_vac = max(Decimal("0"), Decimal(dias_vac) - tomados)

        # --- conceptos ---
        cesantias = total_base / 360 * dias_ces
        intereses = cesantias * dias_ces * TASA_INTERESES / 360
        prima = total_base / 360 * dias_prima
        vacaciones = sueldo / 720 * pendientes_vac
        # Salario pendiente, extras e indemnizacion solo se pagan al terminar el contrato.
        dias_pend = _dec(dias_salario_pendientes) if not parcial else Decimal("0")
        salario_pendiente = sueldo / 30 * dias_pend
        extras = _dec(horas_extras) if not parcial else Decimal("0")
        indemn = _dec(indemnizacion) if not parcial else Decimal("0")

        total_devengos = (
            cesantias + intereses + prima + vacaciones + salario_pendiente + extras + indemn
        )

        # Salud y pension solo recaen sobre lo que es salario (pendiente y extras), no sobre prestaciones.
        base_ded = (salario_pendiente + extras) if aplicar_deducciones_ss else Decimal("0")
        salud = base_ded * PCT_SALUD / 100
        pension = base_ded * PCT_PENSION / 100
        otras = _dec(otras_deducciones) if not parcial else Decimal("0")
        total_deducciones = salud + pension + otras
        valor = total_devengos - total_deducciones

        valor_q = _q(valor)
        return {
            "fecha_inicio_contrato": fecha_inicio,
            "fecha_terminacion": fin,
            "sueldo_basico": _q(sueldo),
            "auxilio_transporte": _q(auxilio),
            "promedio_salario_variable": _q(variable),
            "total_base_liquidacion": _q(total_base),
            "sanciones_dias": _q(_dec(sanciones_dias)),
            "tiempo_laborado_dias": dias_360(fecha_inicio, fin),
            "horas_extras_pendientes": _q(extras),
            "dias_salario_pendientes": int(dias_pend),
            "salario_pendiente": _q(salario_pendiente),
            "fecha_corte_prima": corte_prima if dias_prima else None,
            "fecha_corte_cesantias": corte_ces if dias_ces else None,
            "fecha_corte_vacaciones": corte_vac if dias_vac else None,
            "dias_prima": dias_prima,
            "dias_cesantias": dias_ces,
            "dias_intereses": dias_ces,
            "dias_vacaciones": dias_vac,
            "dias_vacaciones_tomadas": _q(tomados),
            "dias_vacaciones_pendientes": _q(pendientes_vac),
            "valor_vacaciones": _q(vacaciones),
            "valor_cesantias": _q(cesantias),
            "valor_intereses_cesantias": _q(intereses),
            "valor_prima": _q(prima),
            "indemnizacion": _q(indemn),
            "base_deducciones": _q(base_ded),
            "deduccion_salud": _q(salud),
            "deduccion_pension": _q(pension),
            "otras_deducciones": _q(otras),
            "total_devengos": _q(total_devengos),
            "total_deducciones": _q(total_deducciones),
            "valor_liquidacion": valor_q,
            "valor_en_letras": LiquidacionFormalService.en_letras(valor_q),
        }

    @staticmethod
    def en_letras(valor: Decimal) -> str:
        """'Tres millones ... pesos M/CTE' (el formato oficial lo antecede con 'LA SUMA DE:')."""
        return monto_a_letras(valor.quantize(_PESO, rounding=ROUND_HALF_UP))

    # Campos de la hoja que se guardan tal cual en LiquidacionPrestacion.
    CAMPOS_MODELO = (
        "fecha_inicio_contrato",
        "fecha_terminacion",
        "sueldo_basico",
        "auxilio_transporte",
        "promedio_salario_variable",
        "total_base_liquidacion",
        "sanciones_dias",
        "tiempo_laborado_dias",
        "fecha_corte_prima",
        "fecha_corte_cesantias",
        "fecha_corte_vacaciones",
        "dias_prima",
        "dias_cesantias",
        "dias_intereses",
        "dias_vacaciones",
        "dias_vacaciones_tomadas",
        "dias_vacaciones_pendientes",
        "valor_vacaciones",
        "valor_cesantias",
        "valor_intereses_cesantias",
        "valor_prima",
        "horas_extras_pendientes",
        "dias_salario_pendientes",
        "salario_pendiente",
        "indemnizacion",
        "base_deducciones",
        "deduccion_salud",
        "deduccion_pension",
        "otras_deducciones",
        "total_devengos",
        "total_deducciones",
        "valor_en_letras",
    )

    @classmethod
    def campos_modelo(cls, formal: dict, *, causa="", cargo="", elaborado_por="") -> dict:
        """Valores de la hoja listos para `LiquidacionPrestacion(**campos)`."""
        campos = {k: formal[k] for k in cls.CAMPOS_MODELO}
        campos.update(causa_liquidacion=causa, cargo=cargo, elaborado_por=elaborado_por)
        return campos

    @staticmethod
    def opciones_desde(datos) -> dict:
        """Lee de un request (JSON o query string) los datos opcionales de la hoja oficial."""
        from decimal import InvalidOperation

        from rest_framework.exceptions import ValidationError

        def numero(clave, *alias):
            for k in (clave, *alias):
                crudo = datos.get(k)
                if crudo not in (None, ""):
                    try:
                        valor = Decimal(str(crudo))
                    except InvalidOperation:
                        raise ValidationError({k: "Debe ser un numero."}) from None
                    if valor < 0:
                        raise ValidationError({k: "No puede ser negativo."})
                    return valor
            return None

        def fecha(clave):
            crudo = datos.get(clave)
            if crudo in (None, ""):
                return None
            valor = _fecha(crudo)
            if valor is None:
                raise ValidationError({clave: "Fecha no valida (AAAA-MM-DD)."})
            return valor

        opciones = {}
        for clave in ("fecha_corte_prima", "fecha_corte_cesantias", "fecha_corte_vacaciones"):
            if (valor := fecha(clave)) is not None:
                opciones[clave] = valor
        for clave, alias in (
            ("dias_vacaciones_tomadas", ()),
            ("promedio_salario_variable", ()),
            ("horas_extras", ("horas_extras_pendientes",)),
            ("sanciones_dias", ()),
        ):
            if (valor := numero(clave, *alias)) is not None:
                opciones[clave] = valor
        crudo = str(datos.get("aplicar_deducciones_ss", "")).lower()
        opciones["aplicar_deducciones_ss"] = crudo in ("1", "true", "on", "si")
        return opciones
