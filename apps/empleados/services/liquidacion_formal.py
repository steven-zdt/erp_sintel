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
from apps.empleados.services.plantilla_parametros import ParametrosNormativos

_Q = Decimal("0.01")
_PESO = Decimal("1")


def _cop(valor: Decimal) -> str:
    """$1.234.567 (sin decimales) para las formulas legibles del desglose."""
    return "$" + f"{valor.quantize(_PESO, rounding=ROUND_HALF_UP):,.0f}".replace(",", ".")


def _num(valor: Decimal) -> str:
    return f"{valor.normalize():f}"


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


def _dia_comercial(f: date, febrero_30: bool) -> int:
    """Dia del mes en base comercial: el 31 cuenta 30 y, si la plantilla lo manda, el ultimo dia
    de febrero tambien (el mes comercial tiene 30 dias)."""
    if febrero_30 and f.month == 2 and (f + timedelta(days=1)).month == 3:
        return 30
    return min(f.day, 30)


def dias_360(inicio: date, fin: date, febrero_30: bool = False) -> int:
    """Dias entre dos fechas en base 30/360, contando ambos extremos."""
    d1 = _dia_comercial(inicio, febrero_30)
    d2 = _dia_comercial(fin, febrero_30)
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
        parametros: ParametrosNormativos | None = None,
        conceptos_causados: dict | None = None,
        dias_no_remunerados=0,
        ajustes_prima: dict | None = None,
    ) -> dict:
        """Calcula la hoja. Devuelve los valores con los nombres de los campos del modelo.

        `cortes_previos` ({"prima"|"cesantias"|"vacaciones": ultima fecha ya liquidada}) evita volver
        a pagar lo que una liquidacion anterior del mismo contrato ya cubrio: el periodo empieza al
        dia siguiente. En las liquidaciones parciales solo cuenta el concepto del tipo; si no queda
        ningun dia por liquidar se rechaza.

        `parametros` son las reglas normativas (plantilla) con las que se calcula; sin ellas se
        usan las del sistema. `conceptos_causados` ({"prima": bool, ...}) deja fuera lo que el
        contrato no causa. Devuelve ademas `pasos`: el desglose formula por formula.

        Prima de servicios (CST art. 306): `dias_no_remunerados` (licencia no remunerada, suspension)
        se restan de los dias si la plantilla lo manda. `ajustes_prima` son cambios MANUALES sobre lo
        que dice la plantilla, para una prima extralegal o un caso especial: `base`, `dias_anio`,
        `dias`, `extralegal_dias`, `extralegal_pct`, `extralegal_valor` (lo que no venga queda como
        en la plantilla)."""
        reglas = parametros or ParametrosNormativos()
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

        def base_de(seccion: str) -> Decimal:
            """Sueldo mas lo que la plantilla manda incluir en la base de esa prestacion."""
            return (
                sueldo
                + (auxilio if reglas.flag(seccion, "incluir_auxilio") else 0)
                + (variable if reglas.flag(seccion, "incluir_variable") else 0)
            )

        base_ces, base_prima, base_vac = (
            base_de("cesantias"),
            base_de("prima"),
            base_de("vacaciones"),
        )
        # `total_base_liquidacion` de la hoja es la base de cesantias (con la plantilla por
        # defecto las de cesantias y prima coinciden, como en la hoja oficial).
        total_base = base_ces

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

        # Lo que el contrato no causa segun su plantilla (naturaleza) no entra a la liquidacion.
        causa = conceptos_causados or {}
        f30 = reglas.flag("general", "febrero_30")

        def entra_y_causa(concepto: str) -> bool:
            return entra(concepto) and causa.get(concepto, True)

        ajustes = {k: v for k, v in (ajustes_prima or {}).items() if v not in (None, "")}
        dias_prima_legal = dias_360(corte_prima, fin, f30) if entra_y_causa("prima") else 0
        no_rem = int(_dec(dias_no_remunerados)) if dias_prima_legal else 0
        if reglas.flag("prima", "descontar_no_remunerados") and no_rem:
            dias_prima = max(0, dias_prima_legal - no_rem)
        else:
            no_rem = 0
            dias_prima = dias_prima_legal
        if "dias" in ajustes and dias_prima_legal:
            dias_prima = int(_dec(ajustes["dias"]))
        dias_ces = dias_360(corte_ces, fin, f30) if entra_y_causa("cesantias") else 0
        dias_vac = dias_360(corte_vac, fin, f30) if entra_y_causa("vacaciones") else 0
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
        # Los dias de vacaciones se toman en dias HABILES (15 por ano): se llevan a los dias de la
        # formula (360 / 15 = 24 dias de trabajo por cada dia habil disfrutado).
        if reglas.flag("vacaciones", "tomados_en_habiles") and reglas.dec(
            "vacaciones", "dias_habiles_anio"
        ):
            equivalentes = (
                tomados
                * reglas.dec("vacaciones", "dias_anio")
                / reglas.dec("vacaciones", "dias_habiles_anio")
            )
        else:
            equivalentes = tomados
        pendientes_vac = max(Decimal("0"), Decimal(dias_vac) - equivalentes)

        # --- conceptos ---
        anio_ces = reglas.dec("cesantias", "dias_anio")
        tasa_int = reglas.dec("cesantias", "intereses_pct_anual")
        anio_prima = (
            _dec(ajustes["dias_anio"])
            if "dias_anio" in ajustes
            else reglas.dec("prima", "dias_anio")
        )
        if anio_prima <= 0:
            raise ValueError("Los días del año de la prima deben ser mayores que cero.")
        if "base" in ajustes:
            base_prima = _dec(ajustes["base"])
        vac_habiles = reglas.dec("vacaciones", "dias_habiles_anio")
        anio_vac = reglas.dec("vacaciones", "dias_anio")
        dias_mes = reglas.dec("general", "dias_mes")
        dias_mes_prima = dias_mes
        cesantias = base_ces / anio_ces * dias_ces
        intereses = cesantias * dias_ces * tasa_int / 100 / anio_ces
        prima_legal = base_prima / anio_prima * dias_prima
        # Prima extralegal (lo que la empresa da ademas de la ley): dias de salario, % de la legal y/o valor fijo.
        ex_dias = (
            _dec(ajustes["extralegal_dias"])
            if "extralegal_dias" in ajustes
            else reglas.dec("prima", "extralegal_dias")
        )
        ex_pct = (
            _dec(ajustes["extralegal_pct"])
            if "extralegal_pct" in ajustes
            else reglas.dec("prima", "extralegal_pct")
        )
        ex_valor = (
            _dec(ajustes["extralegal_valor"])
            if "extralegal_valor" in ajustes
            else reglas.dec("prima", "extralegal_valor")
        )
        if min(ex_dias, ex_pct, ex_valor) < 0:
            raise ValueError("La prima extralegal no puede ser negativa.")
        extralegal_dias_valor = (
            (base_prima / dias_mes_prima * ex_dias) if dias_prima_legal else Decimal("0")
        )
        extralegal_pct_valor = prima_legal * ex_pct / 100
        extralegal_fijo = ex_valor if dias_prima_legal else Decimal("0")
        prima_extralegal = extralegal_dias_valor + extralegal_pct_valor + extralegal_fijo
        prima = prima_legal + prima_extralegal
        vacaciones = base_vac * vac_habiles / (dias_mes * anio_vac) * pendientes_vac
        # Salario pendiente, extras e indemnizacion solo se pagan al terminar el contrato.
        dias_pend = _dec(dias_salario_pendientes) if not parcial else Decimal("0")
        auxilio_pendiente = (
            auxilio / dias_mes * dias_pend
            if reglas.flag("general", "auxilio_dias_pendientes")
            and reglas.flag("naturaleza", "auxilio_transporte")
            else Decimal("0")
        )
        salario_pend_basico = sueldo / dias_mes * dias_pend
        salario_pendiente = salario_pend_basico + auxilio_pendiente
        extras = _dec(horas_extras) if not parcial else Decimal("0")
        indemn = _dec(indemnizacion) if not parcial else Decimal("0")

        total_devengos = (
            cesantias + intereses + prima + vacaciones + salario_pendiente + extras + indemn
        )

        # Salud y pension solo recaen sobre lo que es salario (pendiente y extras), no sobre prestaciones.
        # (el auxilio de transporte no es base de aportes)
        base_ded = (salario_pend_basico + extras) if aplicar_deducciones_ss else Decimal("0")
        pct_salud = reglas.dec("pila", "salud_empleado_pct")
        pct_pension = reglas.dec("pila", "pension_empleado_pct")
        salud = base_ded * pct_salud / 100
        pension = base_ded * pct_pension / 100
        otras = _dec(otras_deducciones) if not parcial else Decimal("0")
        total_deducciones = salud + pension + otras
        valor = total_devengos - total_deducciones

        valor_q = _q(valor)

        pasos = []

        def paso(concepto: str, formula: str, monto: Decimal):
            pasos.append({"concepto": concepto, "formula": formula, "valor": str(_q(monto))})

        if dias_ces:
            paso(
                "Cesantías",
                f"Base {_cop(base_ces)} ÷ {_num(anio_ces)} × {dias_ces} días",
                cesantias,
            )
            paso(
                "Intereses sobre cesantías",
                f"Cesantías {_cop(cesantias)} × {dias_ces} días × {_num(tasa_int)} % ÷ {_num(anio_ces)}",
                intereses,
            )
        if dias_prima_legal:
            descuento = (
                f" ({dias_prima_legal} días del semestre − {no_rem} sin remunerar)"
                if no_rem
                else ""
            )
            paso(
                "Prima de servicios",
                f"Base {_cop(base_prima)} ÷ {_num(anio_prima)} × {dias_prima} días{descuento}",
                prima_legal,
            )
            if extralegal_dias_valor:
                paso(
                    "Prima extralegal (días de salario)",
                    f"Base {_cop(base_prima)} ÷ {_num(dias_mes_prima)} × {_num(ex_dias)} días",
                    extralegal_dias_valor,
                )
            if extralegal_pct_valor:
                paso(
                    "Prima extralegal (porcentaje)",
                    f"Prima legal {_cop(prima_legal)} × {_num(ex_pct)} %",
                    extralegal_pct_valor,
                )
            if extralegal_fijo:
                paso("Prima extralegal (valor fijo)", "Valor acordado", extralegal_fijo)
        if dias_vac:
            paso(
                "Vacaciones",
                f"Base {_cop(base_vac)} ÷ {_num(dias_mes)} × {_num(vac_habiles)} días por año "
                f"÷ {_num(anio_vac)} × {_num(pendientes_vac)} días pendientes"
                + (
                    f" ({dias_vac} trabajados − {_num(equivalentes)} por {_num(tomados)} días "
                    "hábiles tomados)"
                    if tomados
                    else ""
                ),
                vacaciones,
            )
        if dias_pend:
            paso(
                "Salario pendiente",
                f"Sueldo {_cop(sueldo)} ÷ {_num(dias_mes)} × {_num(dias_pend)} días"
                + (
                    f" + auxilio de transporte {_cop(auxilio)} ÷ {_num(dias_mes)} × {_num(dias_pend)} días"
                    if auxilio_pendiente
                    else ""
                ),
                salario_pendiente,
            )
        if extras:
            paso("Horas extra pendientes", "Valor registrado", extras)
        if indemn:
            paso("Indemnización", "Calculada según el tipo de contrato y la causa", indemn)
        if salud or pension:
            paso(
                "Salud y pensión del empleado",
                f"Base {_cop(base_ded)} × ({_num(pct_salud)} % + {_num(pct_pension)} %)",
                -(salud + pension),
            )
        if otras:
            paso("Otras deducciones", "Valor registrado", -otras)
        paso("Total a pagar", "Devengos − deducciones", valor)

        return {
            "pasos": pasos,
            "fecha_inicio_contrato": fecha_inicio,
            "fecha_terminacion": fin,
            "sueldo_basico": _q(sueldo),
            "auxilio_transporte": _q(auxilio),
            "promedio_salario_variable": _q(variable),
            "total_base_liquidacion": _q(total_base),
            "sanciones_dias": _q(_dec(sanciones_dias)),
            "tiempo_laborado_dias": dias_360(fecha_inicio, fin, f30),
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
            "valor_prima_legal": _q(prima_legal),
            "valor_prima_extralegal": _q(prima_extralegal),
            "dias_prima_no_remunerados": no_rem,
            "base_prima": _q(base_prima),
            "indemnizacion": _q(indemn),
            "auxilio_pendiente": _q(auxilio_pendiente),
            "pct_salud": _num(pct_salud),
            "pct_pension": _num(pct_pension),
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
        # Prima de servicios: dias sin remunerar y cambios manuales sobre la plantilla (prima extralegal).
        if (valor := numero("dias_no_remunerados")) is not None:
            opciones["dias_no_remunerados"] = valor
        ajustes_prima = {}
        for clave, origen in (
            ("base", "prima_base"),
            ("dias_anio", "prima_dias_anio"),
            ("dias", "prima_dias"),
            ("extralegal_dias", "prima_extralegal_dias"),
            ("extralegal_pct", "prima_extralegal_pct"),
            ("extralegal_valor", "prima_extralegal_valor"),
        ):
            if (valor := numero(origen)) is not None:
                ajustes_prima[clave] = valor
        if ajustes_prima:
            opciones["ajustes_prima"] = ajustes_prima
        crudo = str(datos.get("aplicar_deducciones_ss", "")).lower()
        opciones["aplicar_deducciones_ss"] = crudo in ("1", "true", "on", "si")
        return opciones
