"""
Estados financieros NIIF (Grupo 2) generados desde la contabilidad: Estado de Situacion Financiera y Estado de
Resultados, comparativos, con la misma estructura de rubros, notas, porcentajes y variaciones de los estados que
SINTEL presenta (Dic-2025 vs Dic-2024).

Fuente unica: los movimientos de asientos APROBADOS (Modelo Pull: este modulo solo LEE). Cada cuenta del PUC se asigna a
un rubro por el prefijo mas largo que le corresponde (`RUBROS_ESF`, `RUBROS_ER`): el mapeo es la unica regla de
presentacion y se corrige aqui, no en las pantallas. Lo que no calce con ningun rubro cae al rubro de su clase y se
informa en `advertencias` (nunca se pierde un saldo: el balance siempre cuadra).

Anos sin libro: antes del corte de saldos iniciales (2025-12-31) el ERP solo tiene el asiento de apertura, no el
detalle. Para esos anos (comparativo 2024, estado de resultados 2025 y sus notas) se usan los estados PRESENTADOS y
firmados (`apps/contabilidad/data/eeff_presentados.json`), SOLO si el libro no tiene datos de ese corte o periodo, y
cada reporte lo dice en `fuentes` (ERP / PRESENTADO) y en `advertencias`.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django.db.models import Max, Q, Sum

from apps.contabilidad.cierre import sin_cierre
from apps.contabilidad.models import CuentaContable, MovimientoContable, PeriodoContable

RUTA_PRESENTADOS = Path(__file__).resolve().parents[1] / "data" / "eeff_presentados.json"
ERP = "ERP"
PRESENTADO = "PRESENTADO"
SIN_BALANCE_INICIAL = "SIN_BALANCE_INICIAL"
# Corte o periodo anterior al corte de saldos sin libro ni estado presentado (p. ej. oct-2025): no se inventa.
SIN_DATOS = "SIN_DATOS"


@lru_cache(maxsize=1)
def _presentados() -> dict:
    try:
        with open(RUTA_PRESENTADOS, encoding="utf-8") as fh:
            datos = json.load(fh)
    except FileNotFoundError:
        return {}
    return {k: v for k, v in datos.items() if not k.startswith("_")}


def estados_presentados(anio: int) -> dict | None:
    """Estados financieros presentados (firmados) del ano, o None."""
    return _presentados().get(str(anio))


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
    # Los anticipos y saldos a favor de impuestos (1355: retencion a favor, IVA pagado, ICA pagado, anticipo de renta)
    # NO son cartera comercial: se presentan aparte para que la cartera muestre solo lo que deben los clientes.
    (
        "activos_impuestos_corrientes",
        "Activos por Impuestos Corrientes",
        ACTIVO_CORRIENTE,
        8,
        ("1355",),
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
    # Rubro sin prefijos: no sale de una cuenta del PUC sino de reclasificar el efectivo cuando queda en negativo
    # (ver `_saldos_esf`). Un saldo negativo de banco es una obligacion exigible a la vista, no un activo.
    ("sobregiro_bancario", "Sobregiro Bancario", PASIVO_CORRIENTE, 3, ()),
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
    # El superavit de CAPITAL (clase 32: aportes, primas, donaciones) no es una revaluacion: se presenta aparte para no
    # describir como "revaluacion" un aporte de bienes del socio. La naturaleza juridica de cada partida (aporte en
    # especie, aporte por capitalizar, etc.) la define el acta o contrato que la soporta.
    ("superavit_capital", "Superávit de Capital", PATRIMONIO, 10, ("32",)),
    ("superavit_revaluacion", "Superavit por Revaluación", PATRIMONIO, None, ("34", "38")),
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
# Este catalogo agrupa el gasto por NATURALEZA (51 personal, 52 honorarios, 53 impuestos, 54 arrendamientos,
# 55 contribuciones, 56 seguros, 57 servicios, 58 legales, 59 diversos): ninguna cuenta es de la FUNCION de ventas.
# 5145 "Pensiones de jubilacion", 5155 "Gastos medicos y drogas" y 5195 "Otros gastos de personal" son gasto de
# personal, es decir administracion: presentarlos como gasto de ventas mostraba una linea que no existe (su contenido
# real es telefonia, seguros, vigilancia, supermercados, Camara de Comercio, software y hosting). Los estados firmados
# de 2025 los presentaron como gasto de ventas: el comparativo conserva esa cifra y el cambio se revela en las notas.
GASTOS_VENTAS_PREFIJOS = ()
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
        # 5905 (depreciaciones) y 5910 (amortizaciones) pertenecen al grupo 59 del catalogo, pero son gasto operacional
        # de la FUNCION del activo: los bienes depreciados son muebles y enseres de la administracion. Presentarlos en
        # "otros gastos" esconde el gasto del periodo (prefijo mas largo = este rubro gana sobre el "59" de otros).
        ("51", "52", "53", "54", "55", "56", "57", "58", "5905", "5910"),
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
def _saldos(
    hasta: date, desde: date | None = None, excluir: Q | None = None
) -> dict[str, tuple[Decimal, Decimal]]:
    """{codigo: (debe, haber)} de asientos APROBADOS en [desde, hasta]. Sin `desde`, todo lo anterior a `hasta`.
    `excluir` es el filtro del cierre anual (`sin_cierre`)."""
    filtro = {"asiento__estado": APROBADO, "asiento__fecha__lte": hasta}
    if desde is not None:
        filtro["asiento__fecha__gte"] = desde
    filas = (
        MovimientoContable.objects.filter(excluir or Q(), **filtro)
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


MARCA_AJUSTE_APERTURA = "Ajuste de apertura"


def _saldos_ajustes_apertura(dia: date) -> dict[str, tuple[Decimal, Decimal]]:
    """{codigo: (debe, haber)} de los asientos APROBADOS del `dia` marcados como "Ajuste de apertura".

    Son correcciones de los saldos iniciales (pasivos omitidos de la apertura, etc.) fechadas el primer dia del
    periodo: no mueven efectivo y, para el flujo y el estado de cambios en el patrimonio, forman parte del saldo
    inicial y no de los movimientos del periodo.
    """
    filas = (
        MovimientoContable.objects.filter(
            asiento__estado=APROBADO,
            asiento__fecha=dia,
            asiento__descripcion__icontains=MARCA_AJUSTE_APERTURA,
        )
        .values("cuenta_codigo")
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
    )
    return {
        f["cuenta_codigo"]: (f["debe"] or CERO, f["haber"] or CERO)
        for f in filas
        if f["cuenta_codigo"]
    }


def _ajustes_apertura_por_asiento(dia: date) -> list[dict]:
    """Los ajustes de apertura del `dia`, UNO POR COMPROBANTE: [{numero, descripcion, saldos}].

    Un unico renglon "ajustes a los saldos de apertura" esconde conceptos de distinta naturaleza (pasivos omitidos,
    migracion, reclasificaciones). El estado de cambios en el patrimonio los desglosa por comprobante para que cada
    importe sea rastreable a su asiento.
    """
    filas = (
        MovimientoContable.objects.filter(
            asiento__estado=APROBADO,
            asiento__fecha=dia,
            asiento__descripcion__icontains=MARCA_AJUSTE_APERTURA,
        )
        .values("asiento__numero", "asiento__descripcion", "cuenta_codigo")
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
        .order_by("asiento__numero", "cuenta_codigo")
    )
    por_asiento: dict[str, dict] = {}
    for fila in filas:
        numero = fila["asiento__numero"] or ""
        codigo = fila["cuenta_codigo"]
        if not codigo:
            continue
        asiento = por_asiento.setdefault(
            numero,
            {"numero": numero, "descripcion": fila["asiento__descripcion"] or "", "saldos": {}},
        )
        asiento["saldos"][codigo] = (fila["debe"] or CERO, fila["haber"] or CERO)
    return list(por_asiento.values())


def _aportes_en_especie(inicio: date, fin: date) -> Decimal:
    """Altas de propiedad, planta y equipo del periodo cuya contrapartida es patrimonio y que NO movieron efectivo.

    Son transacciones no monetarias (Seccion 7 de NIIF para las Pymes): no se presentan como adquisicion de PPE en
    actividades de inversion ni como aporte recibido en financiacion, sino que se revelan por separado. Un asiento
    cuenta como aporte en especie si acredita una cuenta de patrimonio (clase 3), debita PPE (clase 15) y no toca
    ninguna cuenta de efectivo (clase 11).
    """
    candidatos = set(
        MovimientoContable.objects.filter(
            asiento__estado=APROBADO,
            asiento__fecha__gte=inicio,
            asiento__fecha__lte=fin,
            cuenta_codigo__startswith="3",
            haber__gt=0,
        ).values_list("asiento_id", flat=True)
    )
    if not candidatos:
        return CERO
    lineas: dict[int, list[tuple[str, Decimal]]] = defaultdict(list)
    for asiento_id, codigo, debe in MovimientoContable.objects.filter(
        asiento_id__in=candidatos
    ).values_list("asiento_id", "cuenta_codigo", "debe"):
        lineas[asiento_id].append((codigo or "", debe or CERO))
    total = CERO
    for movimientos in lineas.values():
        if any(codigo.startswith("11") for codigo, _debe in movimientos):
            continue
        total += sum((debe for codigo, debe in movimientos if codigo.startswith("15")), CERO)
    return total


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
    ajustes_apertura_de: date | None = None,
) -> tuple[dict[str, Decimal], dict[str, list[tuple[str, Decimal]]], set[str]]:
    """({rubro: valor}, {rubro: [(codigo, valor)]}, codigos asignados por su clase) al corte.

    Con `ajustes_apertura_de` se suman los asientos "Ajuste de apertura" de ese dia (el primer dia del periodo
    siguiente): el saldo inicial queda ya corregido.
    """
    # El cierre del propio año no cambia el balance: el resultado ya se presenta en patrimonio, y asi se separa
    # igual de las ganancias acumuladas antes y despues de cerrar. Los de años anteriores si cuentan.
    todo = _saldos(corte, excluir=sin_cierre(corte.year))
    if ajustes_apertura_de is not None:
        for codigo, (debe, haber) in _saldos_ajustes_apertura(ajustes_apertura_de).items():
            d0, h0 = todo.get(codigo, (CERO, CERO))
            todo[codigo] = (d0 + debe, h0 + haber)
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
        if clave == "ganancias_ejercicio":
            # Cierre anual sin asiento de cierre: lo que la clase 36 traia de anos anteriores es ganancia ACUMULADA y
            # el movimiento del ano que lo cierra (traslado a 37) tambien; solo lo nuevo del ano es del ejercicio. Asi
            # la utilidad 2025 de la apertura no se presenta como del ejercicio 2026.
            d_prev, h_prev = anterior.get(codigo, (CERO, CERO))
            de_antes = h_prev - d_prev
            del_anio = valor - de_antes
            cierre = CERO
            if de_antes and del_anio and (de_antes > 0) != (del_anio > 0):
                cierre = min(abs(de_antes), abs(del_anio)) * (1 if de_antes > 0 else -1)
            acumulado = de_antes - cierre
            if acumulado:
                valores["ganancias_acumuladas"] += acumulado
                cuentas["ganancias_acumuladas"].append((codigo, acumulado))
            valor = del_anio + cierre
            if not valor:
                continue
        valores[clave] += valor
        cuentas[clave].append((codigo, valor))

    # El flujo de efectivo necesita el saldo REAL de caja y bancos (con su signo), no el presentado: se guarda aparte.
    # Esta clave no esta en RUBROS_ESF, asi que no entra en los totales del balance.
    valores["efectivo_neto_real"] = valores.get("efectivo", CERO)

    # Un saldo NEGATIVO de efectivo no es un activo: es un sobregiro, es decir una obligacion con el banco exigible a
    # la vista. Se reclasifica al pasivo para no presentar "efectivo" en negativo dentro del activo (Seccion 7).
    if valores.get("efectivo", CERO) < CERO:
        sobregiro = -valores["efectivo"]
        valores["sobregiro_bancario"] += sobregiro
        cuentas["sobregiro_bancario"] = [
            (codigo, -valor) for codigo, valor in cuentas.get("efectivo", [])
        ]
        valores["efectivo"] = CERO
        cuentas["efectivo"] = []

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


def _desde_presentado(valores_texto: dict) -> tuple[dict, dict]:
    valores: dict[str, Decimal] = defaultdict(lambda: CERO)
    cuentas: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
    for clave, texto in (valores_texto or {}).items():
        valor = Decimal(str(texto))
        valores[clave] = valor
        if valor:
            cuentas[clave].append(("presentado", valor))
    return valores, cuentas


def _libro_sin_historia() -> bool:
    """True si el libro no tiene movimientos aprobados ANTES del corte de saldos iniciales.

    Es el caso real (lo anterior al corte solo esta en la apertura, fechada en el corte): entonces los anos previos se
    toman de los estados presentados. Si el libro si tiene historia propia, nunca se mezcla con lo presentado.
    """
    from apps.core.corte_saldos import fecha_corte_saldos_iniciales

    return not MovimientoContable.objects.filter(
        asiento__estado=APROBADO, asiento__fecha__lt=fecha_corte_saldos_iniciales()
    ).exists()


def _esf(corte: date, ajustes_apertura_de: date | None = None):
    """Como `_saldos_esf` + la fuente. Sin datos en el libro a ese corte, los del ESF presentado (si existe)."""
    valores, cuentas, por_clase = _saldos_esf(corte, ajustes_apertura_de)
    # Solo ANTES del corte de saldos: en el corte mismo la verdad es la apertura del libro (si falta, se avisa).
    if not any(valores.values()) and corte < _corte_saldos() and _libro_sin_historia():
        p = estados_presentados(corte.year)
        if p and p.get("corte") == corte.isoformat() and p.get("esf"):
            v, c = _desde_presentado(p["esf"])
            return v, c, set(), PRESENTADO
        return valores, cuentas, por_clase, SIN_DATOS
    return valores, cuentas, por_clase, ERP


PRELIMINAR_FUTURO = "PRELIMINAR"
PRELIMINAR_ABIERTO = "PRELIMINAR"
DEFINITIVO = "DEFINITIVO"


def naturaleza_informe(corte: date) -> dict:
    """Si los estados a `corte` son definitivos o preliminares, y por que.

    No se puede presentar como cerrado un periodo que todavia no termina ni uno que sigue abierto en el ERP: mientras
    el corte este en el futuro o su periodo no este CERRADO, el informe se rotula PRELIMINAR. Lo consumen la API y la
    exportacion para que el rotulo viaje con el documento y no dependa de quien lo imprime.
    """
    hoy = date.today()
    if corte > hoy:
        return {
            "estado": PRELIMINAR_FUTURO,
            "definitivo": False,
            "etiqueta": "ESTADOS FINANCIEROS PRELIMINARES — CORTE PROYECTADO",
            "aviso": (
                f"El corte {corte:%d/%m/%Y} es una fecha futura (hoy es {hoy:%d/%m/%Y}): estas cifras son una "
                "proyeccion y no un cierre. No deben presentarse como definitivas ni certificarse."
            ),
        }
    periodo = PeriodoContable.objects.filter(fecha_inicio__lte=corte, fecha_fin__gte=corte).first()
    if periodo is None:
        return {
            "estado": PRELIMINAR_ABIERTO,
            "definitivo": False,
            "etiqueta": "ESTADOS FINANCIEROS PRELIMINARES — PERIODO SIN DEFINIR",
            "aviso": (
                f"No hay un periodo contable que contenga el corte {corte:%d/%m/%Y}: el informe es preliminar."
            ),
        }
    if periodo.estado != "CERRADO":
        return {
            "estado": PRELIMINAR_ABIERTO,
            "definitivo": False,
            "etiqueta": "ESTADOS FINANCIEROS PRELIMINARES — PERIODO ABIERTO",
            "aviso": (
                f"El periodo {periodo.periodo} esta {periodo.estado}: todavia pueden entrar movimientos a ese corte, "
                "asi que el informe es preliminar."
            ),
        }
    return {
        "estado": DEFINITIVO,
        "definitivo": True,
        "etiqueta": f"ESTADOS FINANCIEROS AL {corte:%d/%m/%Y}",
        "aviso": None,
    }


def _corte_saldos() -> date:
    from apps.core.corte_saldos import fecha_corte_saldos_iniciales

    return fecha_corte_saldos_iniciales()


def _er(desde: date, hasta: date):
    """Como `_valores_er` + la fuente. Un ano calendario sin movimientos de resultado en el libro usa el ER presentado."""
    valores, cuentas, por_clase = _valores_er(desde, hasta)
    ano_completo = desde == date(desde.year, 1, 1) and hasta == date(desde.year, 12, 31)
    if ano_completo and not any(cuentas.values()) and _libro_sin_historia():
        p = estados_presentados(desde.year)
        if p and p.get("er"):
            v, c = _desde_presentado(p["er"])
            for item in ESTRUCTURA_ER:
                if item[0] == "subtotal":
                    v[item[1]] = sum((signo * v[clave] for signo, clave in item[3]), CERO)
            return v, c, set(), PRESENTADO
    if not any(cuentas.values()) and hasta < _corte_saldos() and _libro_sin_historia():
        # Periodo anterior al corte que no es un ano presentado completo (p. ej. ene-oct 2025): no hay datos.
        return valores, cuentas, por_clase, SIN_DATOS
    return valores, cuentas, por_clase, ERP


def _aviso_sin_datos(que: str) -> str:
    return (
        f"No hay datos de {que}: es anterior al corte de saldos iniciales y de ese periodo solo se tienen los "
        "estados presentados de cierre de ano."
    )


def _aviso_presentado(columna: str, anio: int) -> str:
    return (
        f"La columna {columna} ({anio}) sale de los estados financieros PRESENTADOS y firmados: el libro del ERP "
        "no tiene ese detalle (es anterior al corte de saldos iniciales)."
    )


def situacion_financiera(
    corte: date,
    comparar_con: date | None = None,
    *,
    comparativo: bool = True,
    detalle: bool = False,
) -> dict:
    """Estado de Situacion Financiera al `corte`, con comparativo (por defecto el mismo dia del año anterior)."""
    comparar_con = (comparar_con or _hace_un_anio(corte)) if comparativo else None
    actual, cuentas_actual, por_clase, fuente = _esf(corte)
    previo, cuentas_previo, por_clase_previo, fuente_prev = (
        _esf(comparar_con) if comparar_con else ({}, {}, set(), None)
    )
    sin_comparativo = None
    if fuente_prev == SIN_DATOS:
        sin_comparativo, comparar_con = comparar_con, None
        previo, por_clase_previo, fuente_prev = {}, set(), None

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
    if fuente == PRESENTADO:
        advertencias.append(_aviso_presentado("actual", corte.year))
    if fuente == SIN_DATOS:
        advertencias.append(_aviso_sin_datos(f"el balance al {corte:%d/%m/%Y}"))
    if (
        corte >= _corte_saldos()
        and _libro_sin_historia()
        and not MovimientoContable.objects.filter(
            asiento__estado=APROBADO, asiento__fecha=_corte_saldos()
        ).exists()
    ):
        advertencias.append(
            f"El libro no tiene el asiento de saldos iniciales al {_corte_saldos():%d/%m/%Y}: el balance no incluye "
            "los saldos de apertura."
        )
    if sin_comparativo:
        advertencias.append(
            _aviso_sin_datos(f"el balance al {sin_comparativo:%d/%m/%Y}")
            + " Se omite la columna comparativa."
        )
    if fuente_prev == PRESENTADO:
        advertencias.append(_aviso_presentado("comparativa", comparar_con.year))
    if totales_previo and fuente_prev == PRESENTADO:
        dif_prev = (
            totales_previo["ACTIVO"] - totales_previo["PASIVO"] - totales_previo["PATRIMONIO"]
        )
        if abs(dif_prev) >= CENTAVO:
            advertencias.append(
                f"El ESF presentado de {comparar_con.year} no cuadra por {_q(dif_prev)} (diferencia del documento)."
            )
    return {
        "corte": corte.isoformat(),
        "corte_comparativo": comparar_con.isoformat() if comparar_con else None,
        "fuentes": {"actual": fuente, "comparativo": fuente_prev},
        "informe": naturaleza_informe(corte),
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
    saldos = _saldos(hasta, desde, excluir=sin_cierre())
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
    actual, cuentas_actual, por_clase, fuente = _er(fecha_inicio, fecha_fin)
    previo, _, por_clase_previo, fuente_prev = (
        _er(comparar_inicio, comparar_fin) if comparar_inicio else ({}, {}, set(), None)
    )
    avisos_sin_datos = []
    if fuente == SIN_DATOS:
        avisos_sin_datos.append(
            _aviso_sin_datos(f"resultados del {fecha_inicio:%d/%m/%Y} al {fecha_fin:%d/%m/%Y}")
        )
    if fuente_prev == SIN_DATOS:
        avisos_sin_datos.append(
            _aviso_sin_datos(
                f"resultados del {comparar_inicio:%d/%m/%Y} al {comparar_fin:%d/%m/%Y}"
            )
            + " Se omite la columna comparativa."
        )
        comparar_inicio = comparar_fin = None
        previo, por_clase_previo, fuente_prev = {}, set(), None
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
    advertencias.extend(avisos_sin_datos)
    for etiqueta_col, fte, anio, valores in (
        ("actual", fuente, fecha_inicio.year, actual),
        ("comparativa", fuente_prev, comparar_inicio.year if comparar_inicio else None, previo),
    ):
        if fte != PRESENTADO:
            continue
        advertencias.append(_aviso_presentado(etiqueta_col, anio))
        declarada = (estados_presentados(anio) or {}).get("utilidad_neta_presentada")
        if declarada and abs(Decimal(declarada) - valores["utilidad_neta"]) >= CENTAVO:
            advertencias.append(
                f"Con los rubros presentados la utilidad {anio} da {_q(valores['utilidad_neta'])}; la presentada es "
                f"{Decimal(declarada)} (diferencia del documento)."
            )
    return {
        "fecha_inicio": fecha_inicio.isoformat(),
        "fecha_fin": fecha_fin.isoformat(),
        "comparar_inicio": comparar_inicio.isoformat() if comparar_inicio else None,
        "comparar_fin": comparar_fin.isoformat() if comparar_fin else None,
        "fuentes": {"actual": fuente, "comparativo": fuente_prev},
        "informe": naturaleza_informe(fecha_fin),
        "lineas": lineas,
        "utilidad_neta": _q(actual["utilidad_neta"]),
        "advertencias": advertencias,
    }


# --------------------------------------------------------------------------------------------------------------------
# Estado de Flujos de Efectivo (metodo indirecto)
# --------------------------------------------------------------------------------------------------------------------
# Gastos que no mueven caja: se suman a la utilidad en el metodo indirecto. Son los grupos del catalogo de este ERP
# (59 "Gastos Diversos"): 5199 deterioro, 5905 depreciaciones, 5910 amortizaciones y 5920 provisiones. NO se incluyen
# 5160 ni 5165, que en este catalogo son "Capacitacion al personal" y "Aportes EPS" y SI se pagan en efectivo.
NO_MONETARIOS_PREFIJOS = ("5199", "5905", "5910", "5920")
# Solo la depreciacion de PPE explica la variacion de PPE (la amortizacion corresponde a intangibles y diferidos).
DEPRECIACION_PPE_PREFIJOS = ("5905",)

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


# --------------------------------------------------------------------------------------------------------------------
# Estado de Cambios en el Patrimonio
# --------------------------------------------------------------------------------------------------------------------
COLUMNAS_PATRIMONIO = (
    ("capital_emitido", "Capital emitido"),
    ("otros_aportes", "Aportes y superávit"),
    ("ganancias_acumuladas", "Ganancias acumuladas"),
    ("ganancias_ejercicio", "Resultado del ejercicio"),
)


def _rubros_patrimonio(saldos: dict[str, tuple[Decimal, Decimal]]) -> dict[str, Decimal]:
    """{rubro del patrimonio: valor} de unos saldos {codigo: (debe, haber)}: solo la clase 3, en su signo de credito."""
    valores: dict[str, Decimal] = defaultdict(lambda: CERO)
    for codigo, (debe, haber) in saldos.items():
        if not codigo.startswith("3"):
            continue
        clave, _fallback = _clave_para(codigo, _PREFIJOS_ESF, RUBRO_POR_CLASE_ESF)
        if clave:
            valores[clave] += haber - debe
    return valores


def _componentes_patrimonio(valores: dict[str, Decimal]) -> dict[str, Decimal]:
    return {
        "capital_emitido": valores.get("capital_emitido", CERO),
        "otros_aportes": valores.get("superavit_capital", CERO)
        + valores.get("superavit_revaluacion", CERO)
        + valores.get("otras_reservas", CERO),
        "ganancias_acumuladas": valores.get("ganancias_acumuladas", CERO),
        "ganancias_ejercicio": valores.get("ganancias_ejercicio", CERO),
    }


def cambios_patrimonio(fecha_inicio: date, fecha_fin: date) -> dict:
    """Estado de Cambios en el Patrimonio del periodo, desde el mismo libro que el balance.

    Filas: saldo inicial, ajustes a los saldos de apertura (asientos "Ajuste de apertura" del primer dia, sin efectivo),
    resultado del periodo, traslados y otros movimientos (aportes, dividendos, traslado de la utilidad anterior) y saldo
    final. `verificacion` compara el patrimonio final con activos menos pasivos del balance.
    """
    previo = fecha_inicio - timedelta(days=1)
    base, _, _, f_base = _esf(previo)
    inicial, _, _, _ = _esf(previo, ajustes_apertura_de=fecha_inicio)
    final, _, _, f_final = _esf(fecha_fin)
    resultado = _er(fecha_inicio, fecha_fin)[0]["utilidad_neta"]
    c_base, c_ini, c_fin = (_componentes_patrimonio(v) for v in (base, inicial, final))
    claves = [c for c, _ in COLUMNAS_PATRIMONIO]

    def fila(clave, etiqueta, valores):
        return {
            "clave": clave,
            "etiqueta": etiqueta,
            "valores": valores,
            "total": sum(valores.values(), CERO),
        }

    en_resultado = {c: (resultado if c == "ganancias_ejercicio" else CERO) for c in claves}
    ajustes = fila(
        "ajustes_apertura",
        "Ajustes a los saldos de apertura (sin efectivo)",
        {c: c_ini[c] - c_base[c] for c in claves},
    )
    # Cada ajuste de apertura, por comprobante: un renglon global no permite identificar su causa.
    ajustes["detalle"] = [
        {
            "numero": a["numero"],
            "descripcion": a["descripcion"],
            "valores": _componentes_patrimonio(_rubros_patrimonio(a["saldos"])),
            "total": sum(_componentes_patrimonio(_rubros_patrimonio(a["saldos"])).values(), CERO),
        }
        for a in _ajustes_apertura_por_asiento(fecha_inicio)
    ]
    filas = [
        fila("saldo_inicial", f"Saldo al {previo:%d/%m/%Y}", c_base),
        ajustes,
        fila("resultado_periodo", "Resultado del periodo", en_resultado),
        fila(
            "otros_movimientos",
            "Aportes, traslado de resultados y otros movimientos",
            {c: c_fin[c] - c_ini[c] - en_resultado[c] for c in claves},
        ),
        fila("saldo_final", f"Saldo al {fecha_fin:%d/%m/%Y}", c_fin),
    ]
    activos = pasivos = patrimonio = CERO
    for clave, _etiqueta, naturaleza, *_ in RUBROS_ESF:
        valor = final.get(clave, CERO)
        if naturaleza in (ACTIVO_CORRIENTE, ACTIVO_NO_CORRIENTE):
            activos += valor
        elif naturaleza == PATRIMONIO:
            patrimonio += valor
        else:
            pasivos += valor
    diferencia = activos - pasivos - patrimonio
    advertencias = []
    if SIN_DATOS in (f_base, f_final):
        advertencias.append(_aviso_sin_datos("el balance de este periodo"))
    return {
        "fecha_inicio": fecha_inicio.isoformat(),
        "fecha_fin": fecha_fin.isoformat(),
        "informe": naturaleza_informe(fecha_fin),
        "columnas": [{"clave": c, "etiqueta": e} for c, e in COLUMNAS_PATRIMONIO],
        "filas": filas,
        "verificacion": {"cuadra": abs(diferencia) < CENTAVO, "diferencia": _q(diferencia)},
        "advertencias": advertencias,
    }


def _flujo_periodo(inicio: date, fin: date) -> tuple[dict[str, Decimal], Decimal, Decimal, str]:
    """({linea: valor}, efectivo al inicio, efectivo al final, fuente) del periodo.

    Un ano anterior al corte (2025) se arma con el ESF presentado al inicio (2024), el del libro al final y la
    utilidad del ER presentado: asi el flujo se puede generar aunque el libro no tenga ese detalle.
    """
    antes, _, _, f_antes = _esf(inicio - timedelta(days=1), ajustes_apertura_de=inicio)
    despues, _, _, f_despues = _esf(fin)

    def delta(*claves) -> Decimal:
        return sum((despues.get(c, CERO) - antes.get(c, CERO) for c in claves), CERO)

    er_valores, _, _, f_er = _er(inicio, fin)
    utilidad = er_valores["utilidad_neta"]
    fuente = PRESENTADO if PRESENTADO in (f_antes, f_despues, f_er) else ERP
    if SIN_DATOS in (f_antes, f_despues, f_er):
        # Sin balance al inicio o al final (ni en el libro ni presentado) el flujo no es representativo.
        fuente = SIN_BALANCE_INICIAL
    no_monetarios = depreciacion_ppe = CERO
    for codigo, (debe, haber) in _saldos(fin, inicio, excluir=sin_cierre()).items():
        if codigo.startswith(NO_MONETARIOS_PREFIJOS):
            no_monetarios += debe - haber
        if codigo.startswith(DEPRECIACION_PPE_PREFIJOS):
            depreciacion_ppe += debe - haber
    aportes_en_especie = _aportes_en_especie(inicio, fin)

    valores = {
        "utilidad_ejercicio": utilidad,
        "depreciacion_amortizacion": no_monetarios,
        "var_cuentas_por_cobrar": -delta("cuentas_por_cobrar"),
        "var_inventarios": -delta("inventarios"),
        "var_otros_activos_corrientes": -delta(
            "otros_activos_financieros_corrientes",
            "otros_activos_no_financieros_corrientes",
            "activos_impuestos_corrientes",
        ),
        "var_cuentas_por_pagar": delta("cuentas_por_pagar"),
        "var_impuestos": delta("pasivos_impuestos_corrientes", "pasivos_impuestos_diferidos"),
        "var_beneficios_empleados": delta("beneficios_empleados"),
        "var_otros_pasivos_corrientes": delta("otros_pasivos_no_financieros_corrientes"),
        # La PPE se presenta neta de depreciacion: lo comprado = variacion neta + depreciacion del periodo. Los aportes
        # en especie no se pagaron con efectivo: se descuentan aqui y del aporte patrimonial, y se revelan aparte.
        "adquisicion_ppe": -(
            delta("propiedades_planta_equipo") + depreciacion_ppe - aportes_en_especie
        ),
        "var_inversiones": -delta("inversiones_sociedades"),
        "var_otros_activos_no_corrientes": -delta("otros_activos", "activos_impuestos_diferidos"),
        "var_obligaciones_financieras": delta(
            "otros_pasivos_financieros_corrientes", "otros_pasivos_financieros_no_corrientes"
        ),
        "aportes_patrimonio": delta(
            "capital_emitido", "superavit_capital", "superavit_revaluacion", "otras_reservas"
        )
        - aportes_en_especie,
        # Lo que el patrimonio cambio por encima de la utilidad y de los aportes: dividendos, ajustes de periodos
        # anteriores, etc.
        "distribucion_utilidades": delta("ganancias_acumuladas", "ganancias_ejercicio") - utilidad,
        # Fuera de las actividades del flujo (no esta en LINEAS_FLUJO): solo para revelarlo.
        "no_monetarias_aportes_especie": aportes_en_especie,
    }

    # El saldo real (con signo), no el presentado: si el banco quedo en sobregiro, el flujo debe cerrar en negativo.
    def efectivo_real(saldos: dict[str, Decimal]) -> Decimal:
        return saldos.get("efectivo_neto_real", saldos.get("efectivo", CERO))

    return valores, efectivo_real(antes), efectivo_real(despues), fuente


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
    actual, inicial, final, fuente = _flujo_periodo(fecha_inicio, fecha_fin)
    previo, inicial_prev, final_prev, fuente_prev = (
        _flujo_periodo(comparar_inicio, comparar_fin) if comparar_inicio else ({}, None, None, None)
    )
    sin_comparativo = None
    if fuente_prev == SIN_BALANCE_INICIAL:
        # No hay balance al inicio del periodo comparativo: se omite la columna en vez de mostrar un flujo desde 0.
        sin_comparativo = comparar_inicio.year
        comparar_inicio = comparar_fin = None
        previo, inicial_prev, final_prev, fuente_prev = {}, None, None, None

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
        "informe": naturaleza_informe(fecha_fin),
        "actividades": actividades,
        "resumen": resumen,
        # Transacciones que no movieron efectivo: se revelan fuera de las actividades (Seccion 7.18).
        "no_monetarias": [
            {
                "clave": "aportes_especie",
                "etiqueta": "Propiedad, planta y equipo recibida del socio (aporte en especie)",
                "valor": _q(actual["no_monetarias_aportes_especie"]),
            }
        ]
        if actual.get("no_monetarias_aportes_especie")
        else [],
        "verificacion": {"cuadra": abs(diferencia) < CENTAVO, "diferencia": _q(diferencia)},
        "fuentes": {"actual": fuente, "comparativo": fuente_prev},
        "advertencias": [
            _aviso_presentado(col, anio)
            for col, fte, anio in (
                ("actual", fuente, fecha_inicio.year),
                ("comparativa", fuente_prev, comparar_inicio.year if comparar_inicio else None),
            )
            if fte == PRESENTADO
        ]
        + (
            [
                f"Sin balance al inicio de {sin_comparativo} (ni en el libro ni presentado) no se presenta el "
                "flujo comparativo."
            ]
            if sin_comparativo
            else []
        )
        + (
            [
                "Sin balance al inicio del periodo (ni en el libro ni presentado): el flujo parte de 0 y no es "
                "representativo."
            ]
            if fuente == SIN_BALANCE_INICIAL
            else []
        ),
    }


# --------------------------------------------------------------------------------------------------------------------
# Notas a los estados financieros (fase C)
# --------------------------------------------------------------------------------------------------------------------
ETIQUETAS_SINTETICAS = {
    "resultados-anteriores": "Resultados de ejercicios anteriores sin cerrar",
    "resultado-del-ejercicio": "Resultado del ejercicio en curso (cuentas de resultado)",
    "presentado": "Según los estados financieros presentados y firmados (año sin detalle en el libro)",
}

# Politicas contables: texto base de las notas de SINTEL; se ajusta aqui si cambia la politica de la empresa.
POLITICAS_CONTABLES = [
    "Los estados financieros se preparan bajo las Normas Internacionales de Información Financiera (NIIF), Grupo 2.",
    "Unidad monetaria: el peso colombiano. Las cuentas por cobrar y por pagar en moneda extranjera se convierten a la "
    "tasa representativa del mercado al cierre y la diferencia en cambio se registra en resultados.",
    "Deudores comerciales: se reconocen por el valor de la venta; se provisionan las pérdidas esperadas sobre la cartera vencida.",
    "Inventarios: se miden al menor entre el costo y el valor neto realizable (costo promedio ponderado).",
    "Propiedades, planta y equipo: se registran por su costo de adquisición y se deprecian por el método de línea recta.",
    "Beneficios a empleados: obligaciones laborales consolidadas por prestaciones legales y extralegales.",
    "Ingresos, costos y gastos: se reconocen por el sistema de causación.",
]

# (numero, titulo, rubros del balance, rubros del estado de resultados)
NOTAS_DEFINICION = [
    (3, "Efectivo y equivalentes al efectivo", ("efectivo", "sobregiro_bancario"), ()),
    (4, "Deudores comerciales y otras cuentas por cobrar", ("cuentas_por_cobrar",), ()),
    (5, "Inventarios corrientes", ("inventarios",), ()),
    (6, "Propiedades, planta y equipo", ("propiedades_planta_equipo",), ()),
    (7, "Instrumentos financieros del pasivo: cuentas por pagar", ("cuentas_por_pagar",), ()),
    # La nota de impuestos muestra los dos lados (lo que se debe y los anticipos y saldos a favor) para que se vea si
    # un mismo credito fiscal esta en el activo y en el pasivo a la vez.
    (
        8,
        "Impuestos corrientes: pasivos, anticipos y saldos a favor",
        ("pasivos_impuestos_corrientes", "activos_impuestos_corrientes"),
        (),
    ),
    (9, "Beneficios a empleados", ("beneficios_empleados",), ()),
    (
        10,
        "Patrimonio",
        # La nota del patrimonio incluye el RESULTADO DEL EJERCICIO: sin el, su total no coincide con el patrimonio del
        # estado de situacion financiera (la nota 11 explica como se compone ese resultado, no lo sustituye).
        (
            "capital_emitido",
            "superavit_capital",
            "superavit_revaluacion",
            "otras_reservas",
            "ganancias_acumuladas",
            "ganancias_ejercicio",
        ),
        (),
    ),
    (11, "Ganancias y pérdidas del ejercicio", ("ganancias_ejercicio",), ()),
    (12, "Ingresos de actividades ordinarias", (), ("ingresos_ordinarios",)),
    (13, "Costo de ventas", (), ("costo_ventas",)),
    (14, "Gastos operacionales de administración", (), ("gastos_administracion",)),
    (15, "Gastos de ventas", (), ("gastos_ventas",)),
    (16, "Gastos financieros y otros gastos", (), ("gastos_financieros", "otros_gastos")),
]


def _cartera_por_tercero(corte: date) -> list[dict]:
    """Saldo de clientes (cuenta 1305) por tercero al corte: la tabla de cartera de la nota 4."""
    filas = (
        MovimientoContable.objects.filter(
            asiento__estado=APROBADO,
            asiento__fecha__lte=corte,
            cuenta_codigo__startswith="1305",
        )
        .values("tercero_nit")
        .annotate(razon=Max("tercero_razon_social"), debe=Sum("debe"), haber=Sum("haber"))
        .order_by("tercero_nit")
    )
    terceros = []
    for fila in filas:
        saldo = (fila["debe"] or CERO) - (fila["haber"] or CERO)
        if saldo:
            terceros.append(
                {
                    "nit": fila["tercero_nit"] or "",
                    "tercero": fila["razon"] or "Sin tercero identificado",
                    "valor": _q(saldo),
                }
            )
    return terceros


def _filas_nota(
    actual: list[tuple[str, Decimal]], previo: list[tuple[str, Decimal]] | None, nombres
):
    """Una fila por cuenta con su valor y el del comparativo (None si no hay comparativo)."""
    valores = {c: v for c, v in actual}
    anteriores = {c: v for c, v in (previo or [])}
    filas = []
    for codigo in sorted(set(valores) | set(anteriores)):
        valor, anterior = valores.get(codigo, CERO), anteriores.get(codigo, CERO)
        if not valor and not anterior:
            continue
        filas.append(
            {
                "codigo": codigo,
                "descripcion": ETIQUETAS_SINTETICAS.get(codigo)
                or nombres.get(codigo, f"Cuenta {codigo}"),
                "valor": _q(valor),
                "valor_anterior": _q(anterior) if previo is not None else None,
            }
        )
    return filas


def notas_estados_financieros(
    corte: date, comparar_con: date | None = None, *, comparativo: bool = True
) -> dict:
    """
    Notas a los estados financieros del año que termina en `corte` (1 de enero a `corte`), con el mismo numero y
    orden de las notas de 2025. Cada nota sale de las cuentas del PUC de su rubro, asi que SIEMPRE concilia con el
    estado de situacion financiera y el de resultados (`total`); las notas 1 y 2 son texto.
    """
    from apps.empresa.models import Empresa

    inicio = date(corte.year, 1, 1)
    comparar_con = (comparar_con or _hace_un_anio(corte)) if comparativo else None
    esf, cuentas_esf, _, f_esf = _esf(corte)
    esf_prev, cuentas_esf_prev, _, f_esf_prev = (
        _esf(comparar_con) if comparar_con else ({}, {}, set(), None)
    )
    if comparar_con:
        er_prev, cuentas_er_prev, _, f_er_prev = _er(_hace_un_anio(inicio), comparar_con)
    else:
        er_prev, cuentas_er_prev, f_er_prev = {}, {}, None
    er, cuentas_er, _, f_er = _er(inicio, corte)
    if comparar_con and f_esf_prev == SIN_DATOS and f_er_prev == SIN_DATOS:
        # Comparativo anterior al corte sin libro ni estado presentado (p. ej. oct-2025): no se inventa.
        comparar_con = None
        esf_prev, cuentas_esf_prev, er_prev, cuentas_er_prev = {}, {}, {}, {}
        f_esf_prev = f_er_prev = None
    presentado_anio = estados_presentados(corte.year)
    detalle_presentado = (
        (presentado_anio or {}).get("notas", {})
        if presentado_anio and presentado_anio.get("corte") == corte.isoformat()
        else {}
    )

    codigos = {
        c
        for lista in (
            *cuentas_esf.values(),
            *cuentas_esf_prev.values(),
            *cuentas_er.values(),
            *cuentas_er_prev.values(),
        )
        for c, _v in lista
    }
    nombres = _nombres(codigos)

    notas = []
    empresa = Empresa.get_solo()
    if empresa:
        notas.append(
            {
                "numero": 1,
                "titulo": "Norma general de revelaciones",
                "tipo": "TEXTO",
                "texto": (
                    f"La empresa {empresa.razon_social}, con NIT {empresa.nit}"
                    + (f"-{empresa.dv}" if empresa.dv else "")
                    + f", tiene su domicilio principal en {empresa.ciudad or 'la ciudad registrada'}, {empresa.pais}."
                    + (
                        f" Actividad económica principal (CIIU): {empresa.ciiu_principal}."
                        if empresa.ciiu_principal
                        else ""
                    )
                    + f" Los estados financieros corresponden al periodo del {inicio:%d/%m/%Y} al {corte:%d/%m/%Y}."
                ),
                "filas": [],
            }
        )
    notas.append(
        {
            "numero": 2,
            "titulo": "Principales políticas y prácticas contables",
            "tipo": "TEXTO",
            "texto": " ".join(POLITICAS_CONTABLES),
            "filas": [],
        }
    )

    for numero, titulo, rubros_esf, rubros_er in NOTAS_DEFINICION:
        actual: list[tuple[str, Decimal]] = []
        previo: list[tuple[str, Decimal]] = []
        total, total_prev = CERO, CERO
        for clave in rubros_esf:
            actual += cuentas_esf.get(clave, [])
            previo += cuentas_esf_prev.get(clave, [])
            total += esf.get(clave, CERO)
            total_prev += esf_prev.get(clave, CERO)
        for clave in rubros_er:
            actual += cuentas_er.get(clave, [])
            previo += cuentas_er_prev.get(clave, [])
            total += er.get(clave, CERO)
            total_prev += er_prev.get(clave, CERO)
        filas = _filas_nota(actual, previo if comparar_con else None, nombres)
        nota = {
            "numero": numero,
            "titulo": titulo,
            "tipo": "TABLA",
            "texto": None,
            "filas": filas,
            "total": {
                "valor": _q(total),
                "valor_anterior": _q(total_prev) if comparar_con else None,
            },
        }
        if str(numero) in detalle_presentado:
            # Desglose de la nota presentada y firmada (el libro no lo tiene: apertura resumida / ano sin detalle).
            nota["detalle_presentado"] = [
                {"descripcion": d["descripcion"], "valor": _q(Decimal(str(d["valor"])))}
                for d in detalle_presentado[str(numero)]
            ]
        if numero == 4:
            nota["terceros"] = _cartera_por_tercero(corte)
        if numero == 11:
            # La nota 11 explica la utilidad: del estado de resultados, no de las cuentas de patrimonio.
            nota["filas"] = [
                {
                    "codigo": clave,
                    "descripcion": etiqueta,
                    "valor": _q(er[clave]),
                    "valor_anterior": _q(er_prev.get(clave, CERO)) if comparar_con else None,
                }
                for clave, etiqueta in (
                    ("ingresos_ordinarios", "Ingresos de actividades ordinarias"),
                    ("costo_ventas", "Costo de ventas"),
                    ("utilidad_bruta", "Utilidad bruta"),
                    ("utilidad_operacional", "Utilidad operacional"),
                    ("utilidad_neta", "Utilidad (pérdida) del ejercicio"),
                )
            ]
        notas.append(nota)

    return {
        "corte": corte.isoformat(),
        "corte_comparativo": comparar_con.isoformat() if comparar_con else None,
        "periodo": {"inicio": inicio.isoformat(), "fin": corte.isoformat()},
        "informe": naturaleza_informe(corte),
        "fuentes": {
            "balance": f_esf,
            "balance_comparativo": f_esf_prev,
            "resultados": f_er,
            "resultados_comparativo": f_er_prev,
        },
        "notas": notas,
    }


def a_json(reporte):
    """El mismo reporte con los importes como texto exacto ('142072048.00'): un float perderia centavos."""
    if isinstance(reporte, Decimal):
        return str(reporte)
    if isinstance(reporte, dict):
        return {k: a_json(v) for k, v in reporte.items()}
    if isinstance(reporte, (list, tuple)):
        return [a_json(v) for v in reporte]
    return reporte
