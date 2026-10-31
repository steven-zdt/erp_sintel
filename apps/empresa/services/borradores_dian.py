"""
Borradores de formularios DIAN para digitar en MUISCA: F-2593 (anticipo bimestral del Regimen Simple, con IVA
bimestral e ICA consolidado) y F-350 (retenciones en la fuente). El ERP no presenta, firma ni paga nada: el
borrador es el insumo que una persona copia en el portal.

F-2593: el numero de casilla es 39 + la fila del lector `services/declaraciones_dian/f2593.py`, comprobado contra
las etiquetas numeradas del PDF real (36, 40, 45-47, 50-56, 60, 61, 63, 66-70, 72). Las formulas reproducen las
casillas de los seis F-2593 de 2025 que SINTEL presento (`apps/empresa/tests/test_borradores_dian.py`).
Las tarifas (Simple e ICA) las define el contador: nunca se toman solas.

F-350: sin numero de casilla. El repositorio no tiene un F-350 presentado del cual tomarlos; se agrupa por
concepto (renta) y por retencion de IVA, con base y valor retenido, y se avisa.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.apps import apps as django_apps

from apps.empresa.services.liquidacion_dian import liquidacion_periodo

CERO = Decimal("0")
MIL = Decimal("1000")

AVISO_REDONDEO = "Los valores se redondean al multiplo de mil mas cercano, como en los formularios que SINTEL ya presento."
AVISO_NO_PRESENTA = (
    "Esto es un borrador: el ERP no presenta ni paga. Revise cada casilla con el contador antes de digitarla en "
    "MUISCA."
)

# casilla -> (clave del lector f2593 o None, concepto como lo trae el formulario)
CONCEPTOS_F2593: dict[int, str] = {
    36: "Tarifa SIMPLE consolidada (%)",
    39: "Ingresos brutos",
    40: "Ingresos no constitutivos de renta",
    41: "Ingresos netos",
    42: "Anticipo SIMPLE",
    43: "Valor del anticipo componente ICA consolidado",
    44: "Valor del anticipo componente SIMPLE nacional",
    45: "Aportes al Sistema General de Pensiones a cargo del empleador, pagados en el bimestre",
    46: "Excedente de aportes a pensiones no solicitado como descuento en el bimestre anterior",
    47: "Aportes a pensiones del bimestre anterior y del bimestre (limitados)",
    48: "Exceso de aportes al Sistema General de Pensiones a cargo del empleador",
    49: "Anticipo neto impuesto unificado SIMPLE",
    50: "Retenciones y autorretenciones a titulo de renta practicadas antes de pertenecer al SIMPLE",
    51: "Excedente anticipo impuesto SIMPLE del bimestre anterior",
    52: "Saldo a favor por impuesto SIMPLE declaracion ano anterior",
    53: "Saldo anticipo SIMPLE",
    54: "Intereses causados por anticipo SIMPLE",
    55: "Pagos anteriores anticipo SIMPLE por este periodo",
    56: "Total a pagar anticipo impuesto SIMPLE",
    57: "Excedente anticipo impuesto SIMPLE",
    66: "Impuesto sobre las ventas generado en el bimestre por operaciones gravadas",
    67: "Impuestos descontables del bimestre",
    68: "Saldo a favor declaracion impuesto sobre las ventas ano gravable anterior",
    69: "Excedente IVA bimestre anterior",
    70: "Retenciones por IVA que le practicaron en el bimestre",
    71: "Saldo impuesto sobre las ventas",
    72: "Intereses causados por impuesto sobre las ventas",
    73: "Pagos anteriores impuesto sobre las ventas por este periodo",
    74: "Total a pagar IVA bimestral",
    75: "Excedente IVA bimestral",
    76: "Valor a pagar ICA",
    77: "Valor a pagar anticipo SIMPLE (etiqueta por confirmar en el formulario)",
    78: "Valor a pagar impuesto nacional al consumo (etiqueta por confirmar en el formulario)",
    79: "Valor a pagar IVA (etiqueta por confirmar en el formulario)",
}

SECCIONES_F2593 = (
    (
        "Anticipo del impuesto unificado SIMPLE",
        (36, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57),
    ),
    ("Liquidacion del impuesto sobre las ventas", (66, 67, 68, 69, 70, 71, 72, 73, 74, 75)),
    ("Valores a pagar", (76, 77, 78, 79)),
)

# Lo que necesita el calculo y que el contador puede aportar; lo demas sale del ERP o del F-2593 anterior.
ENTRADAS_F2593 = (
    "ingresos_brutos",
    "ingresos_no_constitutivos",
    "tarifa",
    "tarifa_ica_por_mil",
    "componente_ica",
    "aportes_pension",
    "excedente_aportes_anterior",
    "retenciones_previas",
    "excedente_anticipo_anterior",
    "saldo_favor_simple_anterior",
    "intereses_anticipo",
    "pagos_anteriores_anticipo",
    "iva_generado",
    "iva_descontable",
    "saldo_favor_iva_anterior",
    "excedente_iva_anterior",
    "reteiva_sufrida",
    "intereses_iva",
    "pagos_anteriores_iva",
)


def _mil(valor: Decimal | int | str | None) -> Decimal:
    """Multiplo de mil mas cercano (los formularios DIAN no llevan pesos sueltos)."""
    d = Decimal(valor or 0)
    return (d / MIL).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * MIL


def calcular_f2593(e: dict[str, Any]) -> dict[int, Decimal | None]:
    """
    Casillas del F-2593 a partir de sus entradas. Sin tarifa ICA ni componente ICA, las casillas que dependen del
    ICA quedan en None (no se adivinan); la parte de IVA se calcula igual.
    """

    def v(k: str) -> Decimal:
        return _mil(e.get(k))

    c: dict[int, Decimal | None] = {}
    c[36] = Decimal(e["tarifa"])
    c[39] = v("ingresos_brutos")
    c[40] = v("ingresos_no_constitutivos")
    c[41] = c[39] - c[40]
    c[42] = _mil(c[41] * c[36] / Decimal(100))
    if e.get("componente_ica") is not None:
        c[43] = v("componente_ica")
    elif e.get("tarifa_ica_por_mil") is not None:
        c[43] = _mil(c[41] * Decimal(e["tarifa_ica_por_mil"]) / MIL)
    else:
        c[43] = None
    c[45] = v("aportes_pension")
    c[46] = v("excedente_aportes_anterior")
    c[50] = v("retenciones_previas")
    c[51] = v("excedente_anticipo_anterior")
    c[52] = v("saldo_favor_simple_anterior")
    c[54] = v("intereses_anticipo")
    c[55] = v("pagos_anteriores_anticipo")
    if c[43] is None:
        for k in (44, 47, 48, 49, 53, 56, 57, 76, 77):
            c[k] = None
    else:
        c[44] = max(c[42] - c[43], CERO)
        c[47] = min(c[45] + c[46], c[44])
        c[48] = c[45] + c[46] - c[47]
        c[49] = c[44] - c[47]
        neto = c[49] - c[50] - c[51] - c[52]
        c[53] = max(neto, CERO)
        c[56] = max(c[53] + c[54] - c[55], CERO)
        c[57] = max(-neto, CERO)
        c[76] = c[43]
        c[77] = c[56]

    c[66] = v("iva_generado")
    c[67] = v("iva_descontable")
    c[68] = v("saldo_favor_iva_anterior")
    c[69] = v("excedente_iva_anterior")
    c[70] = v("reteiva_sufrida")
    c[72] = v("intereses_iva")
    c[73] = v("pagos_anteriores_iva")
    neto_iva = c[66] - c[67] - c[68] - c[69] - c[70]
    c[71] = max(neto_iva, CERO)
    c[74] = max(c[71] + c[72] - c[73], CERO)
    c[75] = max(-neto_iva, CERO)
    c[78] = CERO
    c[79] = c[74]
    return c


def rango_bimestre(anio: int, bimestre: int) -> tuple[date, date]:
    inicio = date(anio, 2 * bimestre - 1, 1)
    fin_mes = 2 * bimestre
    fin = date(anio + 1, 1, 1) if fin_mes == 12 else date(anio, fin_mes + 1, 1)
    return inicio, date.fromordinal(fin.toordinal() - 1)


def rango_mes(anio: int, mes: int) -> tuple[date, date]:
    fin = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
    return date(anio, mes, 1), date.fromordinal(fin.toordinal() - 1)


def _cabecera() -> dict[str, Any]:
    empresa = django_apps.get_model("empresa", "Empresa").get_solo()
    if not empresa:
        return {"nit": "", "dv": "", "razon_social": ""}
    return {
        "nit": empresa.nit or "",
        "dv": empresa.dv or "",
        "razon_social": empresa.razon_social or "",
    }


def _f2593_cargado(anio: int, bimestre: int):
    return (
        django_apps.get_model("empresa", "DeclaracionDian")
        .objects.filter(formulario="F-2593", anio=anio, periodo=bimestre)
        .order_by("-fecha_pago", "-id")
        .first()
    )


def _texto(valor: Decimal | None) -> str | None:
    return None if valor is None else f"{valor:.0f}"


def borrador_f2593(
    anio: int,
    bimestre: int,
    tarifa_simple: Decimal,
    tarifa_ica_por_mil: Decimal | None = None,
    componente_ica: Decimal | None = None,
    ingresos_no_constitutivos: Decimal = CERO,
    aportes_pension: Decimal = CERO,
    saldo_favor_simple_anio_anterior: Decimal = CERO,
    saldo_favor_iva_anio_anterior: Decimal = CERO,
    iva_descontable: Decimal | None = None,
) -> dict[str, Any]:
    inicio, fin = rango_bimestre(anio, bimestre)
    liq = liquidacion_periodo(inicio, fin, tarifa_simple)
    previo = _f2593_cargado(anio, bimestre - 1) if bimestre > 1 else _f2593_cargado(anio - 1, 6)
    ya_cargado = _f2593_cargado(anio, bimestre)
    vp = (previo.valores or {}) if previo else {}

    descontable = liq["compras"]["iva_neto"] if iva_descontable is None else iva_descontable
    entradas = {
        "ingresos_brutos": liq["ventas"]["base_neta"],
        "ingresos_no_constitutivos": ingresos_no_constitutivos,
        "tarifa": tarifa_simple,
        "tarifa_ica_por_mil": tarifa_ica_por_mil,
        "componente_ica": componente_ica,
        "aportes_pension": aportes_pension,
        "excedente_aportes_anterior": vp.get("exceso_aportes_pension"),
        "retenciones_previas": CERO,
        "excedente_anticipo_anterior": vp.get("excedente_anticipo"),
        "saldo_favor_simple_anterior": saldo_favor_simple_anio_anterior,
        "intereses_anticipo": CERO,
        "pagos_anteriores_anticipo": CERO,
        "iva_generado": liq["ventas"]["iva_neto"],
        "iva_descontable": descontable,
        "saldo_favor_iva_anterior": saldo_favor_iva_anio_anterior,
        "excedente_iva_anterior": vp.get("excedente_iva"),
        "reteiva_sufrida": liq["iva"]["reteiva_sufrida"],
        "intereses_iva": CERO,
        "pagos_anteriores_iva": CERO,
    }
    casillas = calcular_f2593(entradas)

    anterior = f"F-2593 {previo.anio} bimestre {previo.periodo}" if previo else None
    sin_anterior = "Sin F-2593 del bimestre anterior cargado en el ERP: 0"
    origen = {
        36: "Dato del contador",
        39: "ERP: base de las ventas aceptadas del bimestre (las notas credito restan)",
        40: "Dato del contador",
        41: "39 - 40",
        42: "41 x tarifa (36)",
        43: (
            "Dato del contador"
            if componente_ica is not None
            else (
                "41 x tarifa ICA por mil (dato del contador)"
                if tarifa_ica_por_mil is not None
                else "Falta la tarifa ICA (por mil): la define el contador"
            )
        ),
        44: "42 - 43",
        45: "Dato del contador (aportes del empleador pagados en el bimestre, segun la PILA)",
        46: f"Casilla 48 del {anterior}" if previo else sin_anterior,
        47: "El menor entre 45 + 46 y 44",
        48: "45 + 46 - 47",
        49: "44 - 47",
        50: "0: SINTEL ya pertenece al SIMPLE",
        51: f"Casilla 57 del {anterior}" if previo else sin_anterior,
        52: "Dato del contador",
        53: "49 - 50 - 51 - 52 (si es positivo)",
        54: "0: si se presenta tarde, el contador calcula los intereses",
        55: "0",
        56: "53 + 54 - 55",
        57: "Excedente si 50 + 51 + 52 supera 49",
        66: "ERP: IVA de las ventas aceptadas del bimestre (las notas credito restan)",
        67: (
            "ERP: IVA de las compras aceptadas (candidato a descontable; lo confirma el contador)"
            if iva_descontable is None
            else "Dato del contador"
        ),
        68: "Dato del contador",
        69: f"Casilla 75 del {anterior}" if previo else sin_anterior,
        70: "ERP: ReteIVA que los clientes le practicaron a SINTEL",
        71: "66 - 67 - 68 - 69 - 70 (si es positivo)",
        72: "0: si se presenta tarde, el contador calcula los intereses",
        73: "0",
        74: "71 + 72 - 73",
        75: "Excedente si 67 + 68 + 69 + 70 supera 66",
        76: "= 43",
        77: "= 56",
        78: "0: el impuesto al consumo no aplica a SINTEL (confirmar con el contador)",
        79: "= 74",
    }
    secciones = [
        {
            "titulo": titulo,
            "casillas": [
                {
                    "casilla": n,
                    "concepto": CONCEPTOS_F2593[n],
                    "valor": (f"{casillas[n]}" if n == 36 else _texto(casillas[n])),
                    "origen": origen[n],
                }
                for n in numeros
            ],
        }
        for titulo, numeros in SECCIONES_F2593
    ]

    total = None
    if casillas[76] is not None:
        total = casillas[76] + casillas[77] + casillas[78] + casillas[79]

    avisos = [AVISO_NO_PRESENTA, AVISO_REDONDEO]
    if casillas[43] is None:
        avisos.append(
            "Sin tarifa ICA (por mil) no se calculan el componente ICA ni las casillas que dependen de el "
            "(44, 47 a 49, 53, 56, 57, 76, 77). En 2025 se declaro 12 por mil en cinco de los seis bimestres."
        )
    elif casillas[43] > casillas[42]:
        avisos.append(
            "El componente ICA supera el anticipo SIMPLE: revise la tarifa ICA con el contador."
        )
    if not previo:
        avisos.append(
            "No hay F-2593 del bimestre anterior cargado en el ERP: los arrastres (casillas 46, 51 y 69) quedan "
            "en 0. Cargue ese formulario en 'Declaraciones presentadas' para que se tomen solos."
        )
    if ya_cargado:
        avisos.append(
            f"Ya hay un F-2593 cargado para este bimestre (formulario {ya_cargado.numero_formulario}): este "
            "borrador sirve solo para comparar."
        )
    if aportes_pension == CERO:
        avisos.append(
            "Aportes a pensiones (casilla 45) en 0: si hubo nomina en el bimestre, ponga lo que el empleador pago "
            "segun la PILA."
        )
    avisos.extend(a for a in liq["avisos"][2:] if a)

    return {
        "formulario": "F-2593",
        "anio": anio,
        "periodo": bimestre,
        "fecha_inicio": inicio.isoformat(),
        "fecha_fin": fin.isoformat(),
        "cabecera": _cabecera(),
        "secciones": secciones,
        "total_a_pagar": _texto(total),
        "f2593_anterior": (
            {
                "anio": previo.anio,
                "periodo": previo.periodo,
                "numero_formulario": previo.numero_formulario,
            }
            if previo
            else None
        ),
        "avisos": avisos,
    }


def _casilla(numero: int, concepto: str, valor: Decimal, origen: str) -> dict[str, Any]:
    return {"casilla": numero, "concepto": concepto, "valor": _texto(valor), "origen": origen}


CONCEPTOS_RETENCION = {
    "HONORARIOS": "Honorarios",
    "COMISIONES": "Comisiones",
    "SERVICIOS": "Servicios",
    "ARRENDAMIENTOS": "Arrendamientos",
    "COMPRAS": "Compras",
    "OTROS": "Otros pagos sujetos a retencion",
}


# Casillas (base, retencion) del F-350 por (concepto, persona del tercero). Tomadas del formulario
# 3510611697553 (2024-10) que SINTEL presento: compras a juridicas 36/49 y a naturales 86/102.
CASILLAS_F350 = {
    ("HONORARIOS", "JURIDICA"): (29, 42),
    ("COMISIONES", "JURIDICA"): (30, 43),
    ("SERVICIOS", "JURIDICA"): (31, 44),
    ("ARRENDAMIENTOS", "JURIDICA"): (33, 46),
    ("COMPRAS", "JURIDICA"): (36, 49),
    ("OTROS", "JURIDICA"): (41, 54),
    ("HONORARIOS", "NATURAL"): (79, 95),
    ("COMISIONES", "NATURAL"): (80, 96),
    ("SERVICIOS", "NATURAL"): (81, 97),
    ("ARRENDAMIENTOS", "NATURAL"): (83, 99),
    ("COMPRAS", "NATURAL"): (86, 102),
    ("OTROS", "NATURAL"): (92, 108),
}
PERSONAS_F350 = {"JURIDICA": "A personas juridicas", "NATURAL": "A personas naturales"}


def borrador_f350(anio: int, mes: int) -> dict[str, Any]:
    from apps.contabilidad.services.selectors import retenciones_declaracion_selector

    inicio, fin = rango_mes(anio, mes)
    datos = retenciones_declaracion_selector(inicio, fin)
    renta = datos["practicadas"]["RETEFUENTE"]
    iva = datos["practicadas"]["RETEIVA"]

    por_casilla = {c: None for c in CASILLAS_F350}
    fuera: list[dict[str, Any]] = []
    for g in renta["por_concepto_persona"]:
        clave = (g["concepto"], g["persona"])
        if clave in por_casilla:
            por_casilla[clave] = g
        else:
            fuera.append(g)

    secciones = []
    total_renta = CERO
    for persona, titulo in PERSONAS_F350.items():
        casillas = []
        for (concepto, p), (c_base, c_ret) in CASILLAS_F350.items():
            if p != persona:
                continue
            g = por_casilla[(concepto, p)]
            nombre = CONCEPTOS_RETENCION[concepto]
            origen = (
                f"{g['documentos']} retencion(es) de {nombre.lower()} del mes"
                if g
                else "Sin retenciones"
            )
            ret = _mil(g["monto"]) if g else CERO
            total_renta += ret
            casillas.append(
                _casilla(
                    c_base,
                    f"{nombre}: base sujeta a retencion",
                    _mil(g["base"]) if g else CERO,
                    origen,
                )
            )
            casillas.append(_casilla(c_ret, f"{nombre}: retencion a titulo de renta", ret, origen))
        secciones.append(
            {"titulo": f"Retenciones a titulo de renta {titulo.lower()}", "casillas": casillas}
        )

    total_iva = _mil(iva["monto"])
    total = total_renta + total_iva
    secciones.append(
        {
            "titulo": "Totales",
            "casillas": [
                _casilla(
                    129,
                    "Menos retenciones practicadas en exceso o indebidas",
                    CERO,
                    "Lo define el contador",
                ),
                _casilla(
                    130,
                    "Total retenciones renta y complementario",
                    total_renta,
                    "Suma de las retenciones de renta",
                ),
                _casilla(
                    131,
                    "Retencion de IVA a responsables del impuesto sobre las ventas",
                    total_iva,
                    "ReteIVA practicada en el mes",
                ),
                _casilla(
                    132,
                    "Retencion de IVA por servicios a no residentes",
                    CERO,
                    "El ERP no registra pagos al exterior",
                ),
                _casilla(
                    133,
                    "Menos retenciones de IVA en exceso o indebidas",
                    CERO,
                    "Lo define el contador",
                ),
                _casilla(134, "Total retenciones IVA", total_iva, "131 + 132 - 133"),
                _casilla(135, "Retenciones impuesto timbre nacional", CERO, "No aplica"),
                _casilla(136, "Total retenciones", total, "130 + 134 + 135"),
                _casilla(
                    137, "Sanciones", CERO, "Solo si se presenta tarde: la liquida el contador"
                ),
                _casilla(138, "Total retenciones mas sanciones", total, "136 + 137"),
            ],
        }
    )

    avisos = [
        AVISO_NO_PRESENTA,
        AVISO_REDONDEO,
        "Casillas tomadas del F-350 3510611697553 (octubre 2024) presentado por SINTEL. Las que no aparecen "
        "(rentas de trabajo, autorretenciones, exterior...) van en 0.",
        "Persona juridica o natural se deduce del NIT del tercero (9 digitos que empiezan por 8 o 9 = juridica).",
        "La ReteICA no va en el F-350: es de la Secretaria de Hacienda de Bogota.",
        "Solo cuentan retenciones de asientos APROBADOS del mes.",
    ]
    for g in fuera:
        motivo = (
            "sin tercero en el asiento"
            if g["persona"] is None
            else "sin concepto DIAN (clasifiquelas en 'Retenciones (F-350)')"
        )
        avisos.append(
            f"{g['documentos']} retencion(es) por {_mil(g['monto'])} quedaron fuera del borrador: {motivo}. "
            "Ubiquelas antes de presentar o el total quedara corto."
        )
    for c in datos["cuadre"]:
        if c["tipo"] in ("RETEFUENTE", "RETEIVA") and c["diferencia"] != 0:
            avisos.append(
                f"{c['tipo']}: la cuenta {c['cuenta']} no cuadra con las retenciones (diferencia "
                f"{c['diferencia']:.2f}). Puede ser retencion de nomina o un asiento manual: revisela."
            )
    if total == CERO:
        avisos.append(
            "Sin retenciones practicadas en el mes: confirme con el contador si se presenta en cero."
        )

    return {
        "formulario": "F-350",
        "anio": anio,
        "periodo": mes,
        "fecha_inicio": inicio.isoformat(),
        "fecha_fin": fin.isoformat(),
        "cabecera": _cabecera(),
        "secciones": secciones,
        "total_renta": _texto(total_renta),
        "total_iva": _texto(total_iva),
        "total_a_pagar": _texto(total),
        "avisos": avisos,
    }
