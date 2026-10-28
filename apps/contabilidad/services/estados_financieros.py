"""
Estados financieros NIIF (Grupo 2) generados desde la contabilidad: Estado de Situacion Financiera y Estado de
Resultados, comparativos, con la misma estructura de rubros, notas, porcentajes y variaciones de los estados que
SINTEL presenta (Dic-2025 vs Dic-2024).

Fuente unica: los movimientos de asientos APROBADOS (Modelo Pull: este modulo solo LEE). Cada cuenta del PUC se asigna a
un rubro por el prefijo mas largo que le corresponde (`RUBROS_ESF`, `RUBROS_ER`): el mapeo es la unica regla de
presentacion y se corrige aqui, no en las pantallas. Lo que no calce con ningun rubro cae al rubro de su clase y se
informa en `advertencias` (nunca se pierde un saldo: el balance siempre cuadra).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum

from apps.contabilidad.models import CuentaContable, MovimientoContable

CERO = Decimal("0")
CENTAVO = Decimal("0.01")
APROBADO = "APROBADO"

# --------------------------------------------------------------------------------------------------------------------
# Estado de Situacion Financiera: (clave, etiqueta, seccion, nota, prefijos del PUC)
# Gana el prefijo mas largo ("1205" gana sobre "12"). `nota` es el numero de la nota en los estados de 2025.
# --------------------------------------------------------------------------------------------------------------------
ACTIVO_CORRIENTE = "ACTIVO_CORRIENTE"
ACTIVO_NO_CORRIENTE = "ACTIVO_NO_CORRIENTE"
PASIVO_CORRIENTE = "PASIVO_CORRIENTE"
PASIVO_NO_CORRIENTE = "PASIVO_NO_CORRIENTE"
PATRIMONIO = "PATRIMONIO"

RUBROS_ESF = [
    ("efectivo", "Efectivo y Equivalentes al Efectivo", ACTIVO_CORRIENTE, 3, ("11",)),
    (
        "otros_activos_financieros_corrientes",
        "Otros Activos Financieros Corrientes",
        ACTIVO_CORRIENTE,
        None,
        ("12",),
    ),
    (
        "cuentas_por_cobrar",
        "Cuentas Comerciales por Cobrar y Otras Cuentas por Cobrar Corrientes",
        ACTIVO_CORRIENTE,
        4,
        ("13",),
    ),
    (
        "otros_activos_no_financieros_corrientes",
        "Otros Activos no Financieros Corrientes",
        ACTIVO_CORRIENTE,
        None,
        ("18",),
    ),
    ("inventarios", "Inventarios Corrientes", ACTIVO_CORRIENTE, 5, ("14",)),
    ("propiedades_planta_equipo", "Propiedades Planta y Equipo", ACTIVO_NO_CORRIENTE, 6, ("15",)),
    (
        "inversiones_sociedades",
        "Inversiones en Sociedades",
        ACTIVO_NO_CORRIENTE,
        None,
        ("1205", "1210"),
    ),
    ("otros_activos", "Otros activos", ACTIVO_NO_CORRIENTE, None, ("17",)),
    (
        "activos_impuestos_diferidos",
        "Activos por Impuestos Diferidos",
        ACTIVO_NO_CORRIENTE,
        None,
        ("1710",),
    ),
    (
        "cuentas_por_pagar",
        "Cuentas por Pagar Comerciales y Otras Cuentas por Pagar",
        PASIVO_CORRIENTE,
        7,
        ("22", "23"),
    ),
    (
        "pasivos_impuestos_corrientes",
        "Pasivos Por Impuestos Corrientes",
        PASIVO_CORRIENTE,
        8,
        ("24",),
    ),
    ("beneficios_empleados", "Beneficios a empleados", PASIVO_CORRIENTE, 9, ("25",)),
    (
        "otros_pasivos_financieros_corrientes",
        "Otros Pasivos Financieros Corrientes",
        PASIVO_CORRIENTE,
        None,
        ("21",),
    ),
    (
        "otros_pasivos_no_financieros_corrientes",
        "Otros Pasivos no Financieros Corrientes",
        PASIVO_CORRIENTE,
        None,
        ("26", "28"),
    ),
    (
        "otros_pasivos_financieros_no_corrientes",
        "Otros pasivos financieros no corrientes",
        PASIVO_NO_CORRIENTE,
        None,
        ("27",),
    ),
    (
        "pasivos_impuestos_diferidos",
        "Pasivos por Impuestos Diferidos",
        PASIVO_NO_CORRIENTE,
        None,
        ("2725",),
    ),
    ("capital_emitido", "Capital Emitido", PATRIMONIO, 10, ("31",)),
    ("superavit_revaluacion", "Superavit por Revaluación", PATRIMONIO, None, ("32", "34", "38")),
    ("ganancias_acumuladas", "Ganancias (Perdidas) Acumuladas", PATRIMONIO, 10, ("37",)),
    ("ganancias_ejercicio", "Ganancias (Perdidas del Ejercicio)", PATRIMONIO, 11, ("36",)),
    ("otras_reservas", "Otras Reservas", PATRIMONIO, None, ("33",)),
]

SECCIONES_ESF = [
    (ACTIVO_CORRIENTE, "Activos corrientes", "ACTIVO"),
    (ACTIVO_NO_CORRIENTE, "Activos no corrientes", "ACTIVO"),
    (PASIVO_CORRIENTE, "Pasivos corrientes", "PASIVO"),
    (PASIVO_NO_CORRIENTE, "Pasivos no corrientes", "PASIVO"),
    (PATRIMONIO, "Patrimonio", "PATRIMONIO"),
]

# Lo que no calce con un rubro cae al de su clase (y se avisa).
RUBRO_POR_CLASE_ESF = {
    "1": "otros_activos",
    "2": "otros_pasivos_no_financieros_corrientes",
    "3": "otras_reservas",
}

# --------------------------------------------------------------------------------------------------------------------
# Estado de Resultados: (clave, etiqueta, nota, naturaleza, prefijos). Naturaleza "C" = ingreso (haber - debe),
# "D" = costo o gasto (debe - haber). El PUC del ERP agrupa los gastos por naturaleza (51 personal, 52 honorarios...),
# asi que el gasto de VENTAS se define por prefijos: ajustar `GASTOS_VENTAS_PREFIJOS` si la empresa clasifica distinto.
# --------------------------------------------------------------------------------------------------------------------
GASTOS_VENTAS_PREFIJOS = ("5145", "5155", "5195")
GASTOS_FINANCIEROS_PREFIJOS = (
    "599545",
)  # el GMF (5340) se presenta en administracion, como en los estados de 2025

RUBROS_ER = [
    ("ingresos_ordinarios", "Ingresos de actividades ordinarias", 12, "C", ("41",)),
    ("costo_ventas", "Costo de ventas", 13, "D", ("61", "62", "7")),
    (
        "gastos_administracion",
        "Gastos operacionales de administración",
        14,
        "D",
        ("51", "52", "53", "54", "55", "56", "57", "58"),
    ),
    ("gastos_ventas", "Gastos de ventas", 15, "D", GASTOS_VENTAS_PREFIJOS),
    ("otros_ingresos", "Otros ingresos", None, "C", ("42",)),
    ("gastos_financieros", "Gastos financieros", 16, "D", GASTOS_FINANCIEROS_PREFIJOS),
    ("otros_gastos", "Otros gastos", 16, "D", ("59",)),
    ("impuesto_renta", "Impuesto de renta y complementarios", None, "D", ("5305",)),
]
RUBRO_POR_CLASE_ER = {
    "4": "otros_ingresos",
    "5": "gastos_administracion",
    "6": "costo_ventas",
    "7": "costo_ventas",
}

# Estructura de presentacion: ("rubro", clave) o ("subtotal", clave, etiqueta, formula como lista de (signo, clave)).
ESTRUCTURA_ER = [
    ("rubro", "ingresos_ordinarios"),
    ("rubro", "costo_ventas"),
    (
        "subtotal",
        "utilidad_bruta",
        "Utilidad bruta",
        [(1, "ingresos_ordinarios"), (-1, "costo_ventas")],
    ),
    ("rubro", "gastos_administracion"),
    ("rubro", "gastos_ventas"),
    (
        "subtotal",
        "utilidad_operacional",
        "Utilidad operacional",
        [(1, "utilidad_bruta"), (-1, "gastos_administracion"), (-1, "gastos_ventas")],
    ),
    ("rubro", "otros_ingresos"),
    ("rubro", "gastos_financieros"),
    ("rubro", "otros_gastos"),
    (
        "subtotal",
        "utilidad_antes_impuestos",
        "Utilidad antes de impuestos",
        [
            (1, "utilidad_operacional"),
            (1, "otros_ingresos"),
            (-1, "gastos_financieros"),
            (-1, "otros_gastos"),
        ],
    ),
    ("rubro", "impuesto_renta"),
    (
        "subtotal",
        "utilidad_neta",
        "Utilidad (pérdida) del ejercicio",
        [(1, "utilidad_antes_impuestos"), (-1, "impuesto_renta")],
    ),
]


def _rubro_por_prefijo(rubros) -> list[tuple[str, str]]:
    """[(prefijo, clave)] ordenado del prefijo mas largo al mas corto."""
    pares = [(p, r[0]) for r in rubros for p in r[-1]]
    return sorted(pares, key=lambda par: -len(par[0]))


_PREFIJOS_ESF = _rubro_por_prefijo(RUBROS_ESF)
_PREFIJOS_ER = _rubro_por_prefijo(RUBROS_ER)


def _clave_para(codigo: str, prefijos, por_clase) -> tuple[str | None, bool]:
    """(clave del rubro, True si fue por el rubro de su clase y no por un prefijo)."""
    for prefijo, clave in prefijos:
        if codigo.startswith(prefijo):
            return clave, False
    return por_clase.get(codigo[:1]), True


# --------------------------------------------------------------------------------------------------------------------
# Lectura de saldos
# --------------------------------------------------------------------------------------------------------------------
def _saldos(hasta: date, desde: date | None = None) -> dict[str, tuple[Decimal, Decimal]]:
    """{codigo: (debe, haber)} de asientos APROBADOS en [desde, hasta]. Sin `desde`, todo lo anterior a `hasta`."""
    filtro = {"asiento__estado": APROBADO, "asiento__fecha__lte": hasta}
    if desde is not None:
        filtro["asiento__fecha__gte"] = desde
    filas = (
        MovimientoContable.objects.filter(**filtro)
        .values("cuenta_codigo", "cuenta__codigo")
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
    )
    acumulado: dict[str, list[Decimal]] = defaultdict(lambda: [CERO, CERO])
    for fila in filas:
        codigo = fila["cuenta_codigo"] or fila["cuenta__codigo"]
        if not codigo:
            continue
        acumulado[codigo][0] += fila["debe"] or CERO
        acumulado[codigo][1] += fila["haber"] or CERO
    return {codigo: (d, h) for codigo, (d, h) in acumulado.items()}


def _nombres(codigos) -> dict[str, str]:
    return dict(
        CuentaContable.objects.filter(codigo__in=list(codigos)).values_list("codigo", "nombre")
    )


def _resultado(saldos: dict[str, tuple[Decimal, Decimal]]) -> Decimal:
    """Utilidad (+) o perdida (-) acumulada en las cuentas de resultado (clases 4 a 7) de `saldos`."""
    total = CERO
    for codigo, (debe, haber) in saldos.items():
        if codigo[:1] == "4":
            total += haber - debe
        elif codigo[:1] in "567":
            total -= debe - haber
    return total


def _hace_un_anio(dia: date) -> date:
    try:
        return dia.replace(year=dia.year - 1)
    except ValueError:  # 29 de febrero
        return dia.replace(year=dia.year - 1, day=28)


def _q(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO)


def _variacion(actual: Decimal, anterior: Decimal | None) -> tuple[Decimal | None, Decimal | None]:
    """(variacion absoluta, variacion relativa en %). La relativa es None si el periodo anterior es cero."""
    if anterior is None:
        return None, None
    absoluta = actual - anterior
    relativa = _q(absoluta / abs(anterior) * 100) if anterior else None
    return _q(absoluta), relativa


def _porcentaje(valor: Decimal, base: Decimal) -> Decimal | None:
    return _q(valor / base * 100) if base else None


# --------------------------------------------------------------------------------------------------------------------
# Estado de Situacion Financiera
# --------------------------------------------------------------------------------------------------------------------
def _saldos_esf(
    corte: date,
) -> tuple[dict[str, Decimal], dict[str, list[tuple[str, Decimal]]], set[str]]:
    """({rubro: valor}, {rubro: [(codigo, valor)]}, codigos asignados por su clase) al corte."""
    todo = _saldos(corte)
    inicio_anio = date(corte.year, 1, 1)
    anterior = _saldos(inicio_anio - timedelta(days=1))

    valores: dict[str, Decimal] = defaultdict(lambda: CERO)
    cuentas: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
    por_clase: set[str] = set()
    natur = {r[0]: r[2] for r in RUBROS_ESF}
    for codigo, (debe, haber) in sorted(todo.items()):
        if codigo[:1] not in "123":
            continue
        clave, fallback = _clave_para(codigo, _PREFIJOS_ESF, RUBRO_POR_CLASE_ESF)
        if clave is None:
            continue
        if fallback:
            por_clase.add(codigo)
        es_activo = natur[clave] in (ACTIVO_CORRIENTE, ACTIVO_NO_CORRIENTE)
        valor = (debe - haber) if es_activo else (haber - debe)
        valores[clave] += valor
        cuentas[clave].append((codigo, valor))

    # Las cuentas de resultado aun no cerradas se presentan en patrimonio: las de años anteriores como ganancias
    # acumuladas y las del año corriente como ganancias del ejercicio.
    previo = _resultado(anterior)
    del_anio = _resultado(todo) - previo
    if previo:
        valores["ganancias_acumuladas"] += previo
        cuentas["ganancias_acumuladas"].append(("resultados-anteriores", previo))
    if del_anio:
        valores["ganancias_ejercicio"] += del_anio
        cuentas["ganancias_ejercicio"].append(("resultado-del-ejercicio", del_anio))
    return valores, cuentas, por_clase


def situacion_financiera(
    corte: date,
    comparar_con: date | None = None,
    *,
    comparativo: bool = True,
    detalle: bool = False,
) -> dict:
    """Estado de Situacion Financiera al `corte`, con comparativo (por defecto el mismo dia del año anterior)."""
    comparar_con = (comparar_con or _hace_un_anio(corte)) if comparativo else None
    actual, cuentas_actual, por_clase = _saldos_esf(corte)
    previo, cuentas_previo, por_clase_previo = (
        _saldos_esf(comparar_con) if comparar_con else ({}, {}, set())
    )

    def total(valores, seccion_tipo):
        return sum(
            (valores.get(r[0], CERO) for r in RUBROS_ESF if _tipo(r[2]) == seccion_tipo),
            CERO,
        )

    def _tipo(seccion):
        return {
            ACTIVO_CORRIENTE: "ACTIVO",
            ACTIVO_NO_CORRIENTE: "ACTIVO",
            PATRIMONIO: "PATRIMONIO",
        }.get(seccion, "PASIVO")

    totales_actual = {t: total(actual, t) for t in ("ACTIVO", "PASIVO", "PATRIMONIO")}
    totales_previo = (
        {t: total(previo, t) for t in ("ACTIVO", "PASIVO", "PATRIMONIO")} if comparar_con else None
    )
    nombres = (
        _nombres({c for lista in cuentas_actual.values() for c, _ in lista}) if detalle else {}
    )

    def linea(clave, etiqueta, nota, valor, valor_prev, base, base_prev):
        absoluta, relativa = _variacion(valor, valor_prev)
        datos = {
            "clave": clave,
            "etiqueta": etiqueta,
            "nota": nota,
            "valor": _q(valor),
            "porcentaje": _porcentaje(valor, base),
            "valor_anterior": _q(valor_prev) if valor_prev is not None else None,
            "porcentaje_anterior": _porcentaje(valor_prev, base_prev)
            if valor_prev is not None
            else None,
            "variacion_absoluta": absoluta,
            "variacion_relativa": relativa,
        }
        return datos

    secciones = []
    for seccion, etiqueta_seccion, tipo in SECCIONES_ESF:
        lineas = []
        for clave, etiqueta, sec, nota, _prefijos in RUBROS_ESF:
            if sec != seccion:
                continue
            valor = actual.get(clave, CERO)
            valor_prev = previo.get(clave, CERO) if comparar_con else None
            fila = linea(
                clave,
                etiqueta,
                nota,
                valor,
                valor_prev,
                totales_actual[tipo],
                totales_previo[tipo] if totales_previo else CERO,
            )
            if detalle:
                fila["cuentas"] = [
                    {"codigo": c, "nombre": nombres.get(c, c), "valor": _q(v)}
                    for c, v in cuentas_actual.get(clave, [])
                ]
            lineas.append(fila)
        subtotal = sum((actual.get(f["clave"], CERO) for f in lineas), CERO)
        subtotal_prev = (
            sum((previo.get(f["clave"], CERO) for f in lineas), CERO) if comparar_con else None
        )
        secciones.append(
            {
                "clave": seccion,
                "etiqueta": etiqueta_seccion,
                "lineas": lineas,
                "total": linea(
                    f"total_{seccion.lower()}",
                    etiqueta_seccion.upper(),
                    None,
                    subtotal,
                    subtotal_prev,
                    totales_actual[tipo],
                    totales_previo[tipo] if totales_previo else CERO,
                ),
            }
        )

    def total_linea(clave, etiqueta, valor, valor_prev):
        return linea(
            clave,
            etiqueta,
            None,
            valor,
            valor_prev,
            valor,
            valor_prev if valor_prev is not None else CERO,
        )

    pasivos_patrimonio = totales_actual["PASIVO"] + totales_actual["PATRIMONIO"]
    pasivos_patrimonio_prev = (
        totales_previo["PASIVO"] + totales_previo["PATRIMONIO"] if totales_previo else None
    )
    diferencia = totales_actual["ACTIVO"] - pasivos_patrimonio
    advertencias = []
    if por_clase or por_clase_previo:
        advertencias.append(
            "Cuentas sin rubro especifico, presentadas en el rubro general de su clase: "
            + ", ".join(sorted(por_clase | por_clase_previo))
        )
    return {
        "corte": corte.isoformat(),
        "corte_comparativo": comparar_con.isoformat() if comparar_con else None,
        "secciones": secciones,
        "totales": {
            "total_activos": total_linea(
                "total_activos",
                "TOTAL ACTIVOS",
                totales_actual["ACTIVO"],
                totales_previo["ACTIVO"] if totales_previo else None,
            ),
            "total_pasivos": total_linea(
                "total_pasivos",
                "TOTAL PASIVOS",
                totales_actual["PASIVO"],
                totales_previo["PASIVO"] if totales_previo else None,
            ),
            "total_patrimonio": total_linea(
                "total_patrimonio",
                "TOTAL PATRIMONIO",
                totales_actual["PATRIMONIO"],
                totales_previo["PATRIMONIO"] if totales_previo else None,
            ),
            "total_pasivos_patrimonio": total_linea(
                "total_pasivos_patrimonio",
                "TOTAL PASIVOS MAS PATRIMONIO",
                pasivos_patrimonio,
                pasivos_patrimonio_prev,
            ),
        },
        "verificacion": {"cuadra": abs(diferencia) < CENTAVO, "diferencia": _q(diferencia)},
        "advertencias": advertencias,
    }


# --------------------------------------------------------------------------------------------------------------------
# Estado de Resultados
# --------------------------------------------------------------------------------------------------------------------
def _valores_er(desde: date, hasta: date):
    saldos = _saldos(hasta, desde)
    natur = {r[0]: r[3] for r in RUBROS_ER}
    valores: dict[str, Decimal] = defaultdict(lambda: CERO)
    cuentas: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
    por_clase: set[str] = set()
    for codigo, (debe, haber) in sorted(saldos.items()):
        if codigo[:1] not in "4567":
            continue
        clave, fallback = _clave_para(codigo, _PREFIJOS_ER, RUBRO_POR_CLASE_ER)
        if clave is None:
            continue
        if fallback:
            por_clase.add(codigo)
        valor = (haber - debe) if natur[clave] == "C" else (debe - haber)
        valores[clave] += valor
        cuentas[clave].append((codigo, valor))
    # Subtotales
    for item in ESTRUCTURA_ER:
        if item[0] == "subtotal":
            valores[item[1]] = sum((signo * valores[clave] for signo, clave in item[3]), CERO)
    return valores, cuentas, por_clase


def estado_resultados(
    fecha_inicio: date,
    fecha_fin: date,
    comparar_inicio: date | None = None,
    comparar_fin: date | None = None,
    *,
    comparativo: bool = True,
    detalle: bool = False,
) -> dict:
    """Estado de Resultados del periodo, con comparativo (por defecto el mismo rango del año anterior)."""
    if comparativo:
        comparar_inicio = comparar_inicio or _hace_un_anio(fecha_inicio)
        comparar_fin = comparar_fin or _hace_un_anio(fecha_fin)
    else:
        comparar_inicio = comparar_fin = None
    actual, cuentas_actual, por_clase = _valores_er(fecha_inicio, fecha_fin)
    previo, _, por_clase_previo = (
        _valores_er(comparar_inicio, comparar_fin) if comparar_inicio else ({}, {}, set())
    )
    base = actual["ingresos_ordinarios"]
    base_prev = previo.get("ingresos_ordinarios", CERO) if comparar_inicio else None
    nombres = (
        _nombres({c for lista in cuentas_actual.values() for c, _ in lista}) if detalle else {}
    )
    etiquetas = {r[0]: (r[1], r[2]) for r in RUBROS_ER}

    lineas = []
    for item in ESTRUCTURA_ER:
        clave = item[1]
        etiqueta, nota = etiquetas[clave] if item[0] == "rubro" else (item[2], None)
        valor = actual[clave]
        valor_prev = previo.get(clave, CERO) if comparar_inicio else None
        absoluta, relativa = _variacion(valor, valor_prev)
        fila = {
            "clave": clave,
            "etiqueta": etiqueta,
            "tipo": item[0],
            "nota": nota,
            "valor": _q(valor),
            "porcentaje_ingresos": _porcentaje(valor, base),
            "valor_anterior": _q(valor_prev) if valor_prev is not None else None,
            "porcentaje_ingresos_anterior": _porcentaje(valor_prev, base_prev)
            if valor_prev is not None
            else None,
            "variacion_absoluta": absoluta,
            "variacion_relativa": relativa,
        }
        if detalle and item[0] == "rubro":
            fila["cuentas"] = [
                {"codigo": c, "nombre": nombres.get(c, c), "valor": _q(v)}
                for c, v in cuentas_actual.get(clave, [])
            ]
        lineas.append(fila)

    advertencias = []
    if por_clase or por_clase_previo:
        advertencias.append(
            "Cuentas sin rubro especifico, presentadas en el rubro general de su clase: "
            + ", ".join(sorted(por_clase | por_clase_previo))
        )
    return {
        "fecha_inicio": fecha_inicio.isoformat(),
        "fecha_fin": fecha_fin.isoformat(),
        "comparar_inicio": comparar_inicio.isoformat() if comparar_inicio else None,
        "comparar_fin": comparar_fin.isoformat() if comparar_fin else None,
        "lineas": lineas,
        "utilidad_neta": _q(actual["utilidad_neta"]),
        "advertencias": advertencias,
    }


# --------------------------------------------------------------------------------------------------------------------
# Estado de Flujos de Efectivo (metodo indirecto)
# --------------------------------------------------------------------------------------------------------------------
DEPRECIACION_PREFIJOS = (
    "5160",
    "5165",
    "5199",
)  # gastos que no mueven caja: se suman a la utilidad

OPERACION = "OPERACION"
INVERSION = "INVERSION"
FINANCIACION = "FINANCIACION"

# (clave, etiqueta, actividad). Cada valor se calcula en `_flujo_periodo` a partir de las VARIACIONES entre el corte
# anterior al periodo y el corte final: un aumento de un activo consume caja; un aumento de un pasivo la genera.
LINEAS_FLUJO = [
    ("utilidad_ejercicio", "Utilidad (pérdida) del ejercicio", OPERACION),
    ("depreciacion_amortizacion", "Depreciación, amortización y provisiones", OPERACION),
    ("var_cuentas_por_cobrar", "(Aumento) disminución en cuentas por cobrar", OPERACION),
    ("var_inventarios", "(Aumento) disminución en inventarios", OPERACION),
    (
        "var_otros_activos_corrientes",
        "(Aumento) disminución en otros activos corrientes",
        OPERACION,
    ),
    ("var_cuentas_por_pagar", "Aumento (disminución) en cuentas por pagar", OPERACION),
    ("var_impuestos", "Aumento (disminución) en impuestos por pagar", OPERACION),
    ("var_beneficios_empleados", "Aumento (disminución) en beneficios a empleados", OPERACION),
    (
        "var_otros_pasivos_corrientes",
        "Aumento (disminución) en otros pasivos corrientes",
        OPERACION,
    ),
    ("adquisicion_ppe", "Adquisición de propiedades, planta y equipo", INVERSION),
    ("var_inversiones", "(Aumento) disminución en inversiones en sociedades", INVERSION),
    (
        "var_otros_activos_no_corrientes",
        "(Aumento) disminución en otros activos no corrientes",
        INVERSION,
    ),
    (
        "var_obligaciones_financieras",
        "Aumento (disminución) en obligaciones financieras",
        FINANCIACION,
    ),
    ("aportes_patrimonio", "Aportes de capital y otros movimientos de patrimonio", FINANCIACION),
    (
        "distribucion_utilidades",
        "Distribución de utilidades y otros movimientos de resultados acumulados",
        FINANCIACION,
    ),
]
ACTIVIDADES_FLUJO = [
    (OPERACION, "Actividades de operación", "Efectivo generado por actividades de operación"),
    (INVERSION, "Actividades de inversión", "Efectivo utilizado en actividades de inversión"),
    (FINANCIACION, "Actividades de financiación", "Efectivo de actividades de financiación"),
]


def _flujo_periodo(inicio: date, fin: date) -> tuple[dict[str, Decimal], Decimal, Decimal]:
    """({linea: valor}, efectivo al inicio, efectivo al final) del periodo."""
    antes, _, _ = _saldos_esf(inicio - timedelta(days=1))
    despues, _, _ = _saldos_esf(fin)

    def delta(*claves) -> Decimal:
        return sum((despues.get(c, CERO) - antes.get(c, CERO) for c in claves), CERO)

    utilidad = _valores_er(inicio, fin)[0]["utilidad_neta"]
    depreciacion = CERO
    for codigo, (debe, haber) in _saldos(fin, inicio).items():
        if codigo.startswith(DEPRECIACION_PREFIJOS):
            depreciacion += debe - haber

    valores = {
        "utilidad_ejercicio": utilidad,
        "depreciacion_amortizacion": depreciacion,
        "var_cuentas_por_cobrar": -delta("cuentas_por_cobrar"),
        "var_inventarios": -delta("inventarios"),
        "var_otros_activos_corrientes": -delta(
            "otros_activos_financieros_corrientes", "otros_activos_no_financieros_corrientes"
        ),
        "var_cuentas_por_pagar": delta("cuentas_por_pagar"),
        "var_impuestos": delta("pasivos_impuestos_corrientes", "pasivos_impuestos_diferidos"),
        "var_beneficios_empleados": delta("beneficios_empleados"),
        "var_otros_pasivos_corrientes": delta("otros_pasivos_no_financieros_corrientes"),
        # La PPE se presenta neta de depreciacion: lo comprado = variacion neta + depreciacion del periodo.
        "adquisicion_ppe": -(delta("propiedades_planta_equipo") + depreciacion),
        "var_inversiones": -delta("inversiones_sociedades"),
        "var_otros_activos_no_corrientes": -delta("otros_activos", "activos_impuestos_diferidos"),
        "var_obligaciones_financieras": delta(
            "otros_pasivos_financieros_corrientes", "otros_pasivos_financieros_no_corrientes"
        ),
        "aportes_patrimonio": delta("capital_emitido", "superavit_revaluacion", "otras_reservas"),
        # Lo que el patrimonio cambio por encima de la utilidad y de los aportes: dividendos, ajustes de periodos
        # anteriores, etc.
        "distribucion_utilidades": delta("ganancias_acumuladas", "ganancias_ejercicio") - utilidad,
    }
    return valores, antes.get("efectivo", CERO), despues.get("efectivo", CERO)


def flujo_efectivo(
    fecha_inicio: date,
    fecha_fin: date,
    comparar_inicio: date | None = None,
    comparar_fin: date | None = None,
    *,
    comparativo: bool = True,
) -> dict:
    """
    Estado de Flujos de Efectivo (indirecto) del periodo, con comparativo (por defecto el mismo rango del año anterior).
    Se calcula con las variaciones del balance, asi que el flujo neto es el CAMBIO de efectivo y `verificacion` lo
    comprueba contra el efectivo inicial y final de la contabilidad.
    """
    if comparativo:
        comparar_inicio = comparar_inicio or _hace_un_anio(fecha_inicio)
        comparar_fin = comparar_fin or _hace_un_anio(fecha_fin)
    else:
        comparar_inicio = comparar_fin = None
    actual, inicial, final = _flujo_periodo(fecha_inicio, fecha_fin)
    previo, inicial_prev, final_prev = (
        _flujo_periodo(comparar_inicio, comparar_fin) if comparar_inicio else ({}, None, None)
    )

    def fila(clave, etiqueta, valor, valor_prev):
        absoluta, relativa = _variacion(valor, valor_prev)
        return {
            "clave": clave,
            "etiqueta": etiqueta,
            "valor": _q(valor),
            "valor_anterior": _q(valor_prev) if valor_prev is not None else None,
            "variacion_absoluta": absoluta,
            "variacion_relativa": relativa,
        }

    actividades = []
    neto = neto_prev = CERO
    for actividad, etiqueta, etiqueta_total in ACTIVIDADES_FLUJO:
        claves = [(c, e) for c, e, a in LINEAS_FLUJO if a == actividad]
        lineas = [
            fila(c, e, actual[c], previo.get(c) if comparar_inicio else None) for c, e in claves
        ]
        total = sum((actual[c] for c, _ in claves), CERO)
        total_prev = sum((previo[c] for c, _ in claves), CERO) if comparar_inicio else None
        neto += total
        neto_prev += total_prev if comparar_inicio else CERO
        actividades.append(
            {
                "clave": actividad,
                "etiqueta": etiqueta,
                "lineas": lineas,
                "total": fila(f"total_{actividad.lower()}", etiqueta_total, total, total_prev),
            }
        )

    diferencia = (final - inicial) - neto
    resumen = {
        "flujo_neto": fila(
            "flujo_neto",
            "Aumento (disminución) neto de efectivo",
            neto,
            neto_prev if comparar_inicio else None,
        ),
        "efectivo_inicial": fila(
            "efectivo_inicial", "Efectivo al inicio del periodo", inicial, inicial_prev
        ),
        "efectivo_final": fila(
            "efectivo_final", "Efectivo al final del periodo", final, final_prev
        ),
    }
    return {
        "fecha_inicio": fecha_inicio.isoformat(),
        "fecha_fin": fecha_fin.isoformat(),
        "comparar_inicio": comparar_inicio.isoformat() if comparar_inicio else None,
        "comparar_fin": comparar_fin.isoformat() if comparar_fin else None,
        "actividades": actividades,
        "resumen": resumen,
        "verificacion": {"cuadra": abs(diferencia) < CENTAVO, "diferencia": _q(diferencia)},
    }


def a_json(reporte):
    """El mismo reporte con los importes como texto exacto ('142072048.00'): un float perderia centavos."""
    if isinstance(reporte, Decimal):
        return str(reporte)
    if isinstance(reporte, dict):
        return {k: a_json(v) for k, v in reporte.items()}
    if isinstance(reporte, list):
        return [a_json(v) for v in reporte]
    return reporte
