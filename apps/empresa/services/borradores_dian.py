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

import calendar
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.apps import apps as django_apps
from django.db.models import Count, Sum
from django.utils import timezone

from apps.empresa.services.liquidacion_dian import (
    MUNICIPIOS,
    liquidacion_periodo,
    municipio_empresa,
)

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
    76: "Valor a pagar ICA municipios o distritos",
    77: "Valor a pagar anticipo SIMPLE",
    78: "Valor a pagar impuesto nacional al consumo de comidas y bebidas",
    79: "Valor a pagar impuesto sobre las ventas",
    # Hoja 2: liquidacion del componente ICA consolidado (Bogota, CIIU 8020 en 2025).
    84: "Ingresos brutos bimestrales en este municipio o distrito",
    88: "Por actividades excluidas o no sujetas y otros ingresos no gravados (y demas exclusiones 85-89)",
    90: "Total ingresos gravables bimestrales en este municipio o distrito",
}

SECCIONES_F2593 = (
    (
        "Anticipo del impuesto unificado SIMPLE",
        (36, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57),
    ),
    ("Componente ICA consolidado (hoja 2)", (84, 88, 90)),
    ("Liquidacion del impuesto sobre las ventas", (66, 67, 68, 69, 70, 71, 72, 73, 74, 75)),
    ("Valores a pagar", (76, 77, 78, 79)),
)

# Tarifa SIMPLE consolidada BIMESTRAL del grupo 2 (art. 908 par. 4 E.T.) segun los ingresos brutos del bimestre
# (casilla 39) en UVT. Fuente: la casilla 36 que MUISCA liquido en los seis F-2593 de 2025 de SINTEL (1,6 % hasta
# 1.000 UVT y 2,0 % de 1.000 a 2.500: los cortes cuadran exactos con la UVT de 2025). Los tramos superiores no se
# han visto en un formulario presentado: no se sugieren y la tarifa la pone el contador.
TRAMOS_SIMPLE_BIMESTRAL = (
    (Decimal("0"), Decimal("1000"), Decimal("1.6")),
    (Decimal("1000"), Decimal("2500"), Decimal("2.0")),
)
# UVT por ano gravable: Res. DIAN 000193 de 2024 (2025) y 000238 de 2025 (2026).
UVT_POR_ANIO = {2025: Decimal("49799"), 2026: Decimal("52374")}
# Tarifa ICA consolidada (por mil) que el municipio reporto a la DIAN para el ano, por actividad: MUISCA la aplica
# en la hoja 2 del F-2593 (casilla 93) y NO deja cambiarla ("107. Aplicacion de tarifa reportada por el municipio").
# 2026: CIIU 8020 en Bogota = 16 por mil, leida del F-2593 v6 de SINTEL 2026 B1 (2026-11-20). En 2025 se
# declararon 12 por mil (tarifa del F-2593 presentado). Se actualiza CADA ANO, como la UVT.
TARIFA_ICA_REPORTADA_POR_ANIO = {2026: Decimal("16")}
# Vencimiento del anticipo bimestral SIMPLE (recibo 2593) por ultimo digito del NIT (sin DV), plan DIAN 2.4.
# Fuente: calendario tributario DIAN 2026 (Decreto 2229 de 2023); tabla por digito tomada de Gerencie y cotejada
# con el PDF oficial (fila nov-dic) y los rangos mensuales de la DIAN. Se actualiza CADA ANO; sin tabla, no se avisa.
# Orden de cada tupla: digitos 1, 2, 3, 4, 5, 6, 7, 8, 9, 0 -> (mes, dia); el bimestre 6 vence el ano siguiente.
_VENC_2026 = {
    1: (5, (12, 13, 14, 15, 19, 20, 21, 22, 25, 26)),
    2: (6, (10, 11, 12, 16, 17, 18, 19, 22, 23, 24)),
    3: (7, (9, 10, 14, 15, 16, 17, 21, 22, 23, 24)),
    4: (9, (9, 10, 11, 14, 15, 16, 17, 18, 21, 22)),
    5: (11, (11, 12, 13, 17, 18, 19, 20, 23, 24, 25)),
    6: (1, (13, 14, 15, 18, 19, 20, 21, 22, 25, 26)),
}
VENCIMIENTOS_F2593_POR_ANIO = {2026: _VENC_2026}
# Los arrastres (46, 51, 69) se calculan hacia atras hasta el ultimo F-2593 presentado, como maximo un ano.
MAX_ENCADENADO = 6
ANIO_MIN_ENCADENADO = min(UVT_POR_ANIO)

# casilla -> clave de `DeclaracionDian.valores` (lector f2593), para comparar con lo presentado.
CLAVE_PRESENTADO = {
    39: "ingresos_brutos",
    40: "ingresos_no_constitutivos",
    41: "ingresos_netos",
    42: "anticipo_simple",
    43: "anticipo_componente_ica",
    44: "anticipo_componente_nacional",
    45: "aportes_pension_pagados",
    46: "excedente_aportes_bimestre_anterior",
    47: "aportes_pension_limitados",
    48: "exceso_aportes_pension",
    49: "anticipo_neto",
    56: "total_pagar_anticipo",
    66: "iva_generado",
    67: "iva_descontable",
    69: "excedente_iva_bimestre_anterior",
    70: "reteiva_practicada_a_la_empresa",
    71: "saldo_iva",
    74: "total_pagar_iva",
    75: "excedente_iva",
    76: "valor_a_pagar_ica",
}

# Lo que necesita el calculo y que el contador puede aportar; lo demas sale del ERP o del F-2593 anterior.
ENTRADAS_F2593 = (
    "ingresos_brutos",
    "ingresos_no_constitutivos",
    "ingresos_excluidos_ica",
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
    c[36] = None if e.get("tarifa") is None else Decimal(e["tarifa"])
    c[39] = v("ingresos_brutos")
    c[40] = v("ingresos_no_constitutivos")
    c[41] = c[39] - c[40]
    c[42] = None if c[36] is None else _mil(c[41] * c[36] / Decimal(100))
    # Hoja 2 (ICA): la base es la casilla 90 = 84 - exclusiones (88 y 85-89), no la 41. En 2025 la exclusion de ICA
    # coincidio con la casilla 40 en los bimestres 1 y 2, pero en el 6 se excluyeron 22.671.000 solo del ICA. Si no
    # se informa una exclusion propia del ICA se usa la 40 (asi se reproducen los bimestres 1 a 5).
    c[84] = c[39]
    c[88] = v("ingresos_excluidos_ica") if e.get("ingresos_excluidos_ica") is not None else c[40]
    c[90] = max(c[84] - c[88], CERO)
    if e.get("componente_ica") is not None:
        c[43] = v("componente_ica")
    elif e.get("tarifa_ica_por_mil") is not None:
        c[43] = _mil(c[90] * Decimal(e["tarifa_ica_por_mil"]) / MIL)
    else:
        c[43] = None
    c[45] = v("aportes_pension")
    c[46] = v("excedente_aportes_anterior")
    c[50] = v("retenciones_previas")
    c[51] = v("excedente_anticipo_anterior")
    c[52] = v("saldo_favor_simple_anterior")
    c[54] = v("intereses_anticipo")
    c[55] = v("pagos_anteriores_anticipo")
    if c[43] is None or c[42] is None:
        for k in (44, 47, 48, 49, 53, 56, 57, 77):
            c[k] = None
        c[76] = c[43]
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


def vencimiento_f2593(anio: int, bimestre: int, nit: str) -> date | None:
    """Fecha limite del recibo 2593 del bimestre segun el ultimo digito del NIT; None sin tabla del ano o sin NIT."""
    tabla = VENCIMIENTOS_F2593_POR_ANIO.get(anio)
    digitos = re.sub(r"\D", "", nit or "")
    if not tabla or not digitos or bimestre not in tabla:
        return None
    mes, dias = tabla[bimestre]
    dia = dias[(int(digitos[-1]) - 1) % 10]  # el 0 es el ultimo de la tupla
    return date(anio + 1 if bimestre == 6 else anio, mes, dia)


def limite_un_mes_calendario(vence: date) -> date:
    """Mismo dia del mes siguiente (o el ultimo del mes): pasado ese dia el retardo supera un mes calendario (art. 914)."""
    mes = vence.month % 12 + 1
    anio = vence.year + (1 if vence.month == 12 else 0)
    return date(anio, mes, min(vence.day, calendar.monthrange(anio, mes)[1]))


def _f2593_cargado(anio: int, bimestre: int):
    return (
        django_apps.get_model("empresa", "DeclaracionDian")
        .objects.filter(formulario="F-2593", anio=anio, periodo=bimestre)
        .order_by("-fecha_pago", "-id")
        .first()
    )


def _texto(valor: Decimal | None) -> str | None:
    return None if valor is None else f"{valor:.0f}"


def _pesos(valor: Decimal | None) -> str:
    """$ 1.234.000 (formato colombiano) para los textos de origen y palancas."""
    return "$ " + f"{Decimal(valor or 0):,.0f}".replace(",", ".")


def tarifa_sugerida(anio: int, ingresos_brutos: Decimal) -> dict[str, Any] | None:
    """Tarifa SIMPLE bimestral del tramo en que caen los ingresos brutos del bimestre (casilla 39), o None.

    None si el ano no tiene UVT registrada o los ingresos caen en un tramo que ningun F-2593 presentado ha
    mostrado: en ese caso la tarifa la pone el contador (no se adivina).
    """
    uvt = UVT_POR_ANIO.get(anio)
    if uvt is None:
        return None
    en_uvt = Decimal(ingresos_brutos or 0) / uvt
    for desde, hasta, tarifa in TRAMOS_SIMPLE_BIMESTRAL:
        if desde <= en_uvt < hasta:
            return {
                "tarifa": tarifa,
                "uvt": uvt,
                "ingresos_uvt": en_uvt.quantize(Decimal("0.1")),
                "desde_uvt": desde,
                "hasta_uvt": hasta,
                "hasta_pesos": _mil(hasta * uvt),
            }
    return None


def tarifa_ica_presentada() -> tuple[Decimal | None, Any]:
    """Ultima tarifa ICA (por mil) leida de un F-2593 presentado, con la declaracion de donde sale."""
    DeclaracionDian = django_apps.get_model("empresa", "DeclaracionDian")
    for d in DeclaracionDian.objects.filter(formulario="F-2593").order_by(
        "-anio", "-periodo", "-fecha_pago"
    ):
        tarifa = ((d.detalle or {}).get("ica") or {}).get("tarifa_por_mil")
        if tarifa:
            return Decimal(str(tarifa)), d
    return None, None


def _cumple_dos_anios(adquirido: date, vendido: date) -> bool:
    """El activo se poseyo 2 anos o mas (art. 300 E.T.: la utilidad de su venta es ganancia ocasional)."""
    try:
        aniversario = adquirido.replace(year=adquirido.year + 2)
    except ValueError:  # 29 de febrero
        aniversario = date(adquirido.year + 2, 3, 1)
    return vendido >= aniversario


def activos_vendidos(inicio: date, fin: date) -> dict[str, list[dict[str, Any]]]:
    """Ventas de activos fijos para el F-2593 (plan DIAN 1.5): casilla 87 (menos de 2 anos) o 37/106 (ganancia
    ocasional). Sin fecha de venta, valor o fecha de adquisicion no se clasifica: queda como bloqueo."""
    ActivoFijo = django_apps.get_model("inventario", "ActivoFijo")
    vendidos = ActivoFijo.objects.filter(estado=ActivoFijo.Estado.VENDIDO).only(
        "codigo", "nombre", "fecha_adquisicion", "fecha_venta", "valor_venta"
    )
    r: dict[str, list[dict[str, Any]]] = {
        "casilla_87": [],
        "ganancia_ocasional": [],
        "incompletos": [],
    }
    for a in vendidos.order_by("codigo"):
        fila = {
            "codigo": a.codigo,
            "nombre": a.nombre,
            "fecha_adquisicion": a.fecha_adquisicion.isoformat() if a.fecha_adquisicion else None,
            "fecha_venta": a.fecha_venta.isoformat() if a.fecha_venta else None,
            "valor_venta": _texto(a.valor_venta) if a.valor_venta is not None else None,
        }
        if a.fecha_venta is None or a.valor_venta is None:
            r["incompletos"].append(fila)
        elif not inicio <= a.fecha_venta <= fin:
            continue
        elif a.fecha_adquisicion is None:
            r["incompletos"].append(fila)
        elif _cumple_dos_anios(a.fecha_adquisicion, a.fecha_venta):
            r["ganancia_ocasional"].append(fila)
        else:
            r["casilla_87"].append(fila)
    return r


def huecos_numeracion_ventas(inicio: date, fin: date) -> list[str]:
    """Consecutivos de venta (por prefijo) que faltan en el ERP entre una factura emitida hasta `fin` y la siguiente
    emitida desde `inicio`: pueden pertenecer al bimestre. Solo FE de venta."""
    Factura = django_apps.get_model("facturas", "Factura")
    por_pref: dict[str, list[tuple[int, date]]] = {}
    for numero, fecha in Factura.objects.filter(
        naturaleza="VENTA", tipo="FE", fecha_emision__year=inicio.year
    ).values_list("numero", "fecha_emision"):
        m = re.fullmatch(r"([A-Za-z]+)(\d+)", numero or "")
        if m:
            por_pref.setdefault(m.group(1).upper(), []).append((int(m.group(2)), fecha.date()))
    faltan = []
    for pref, items in por_pref.items():
        items.sort()
        for (n1, f1), (n2, f2) in zip(items, items[1:], strict=False):
            if n2 - n1 > 1 and f1 <= fin and f2 >= inicio:
                faltan += [f"{pref}{x}" for x in range(n1 + 1, n2)]
    return faltan


def retenciones_indebidas(inicio: date, fin: date) -> dict[str, Any]:
    """ReteFuente y ReteICA que los clientes practicaron en las facturas de venta del bimestre (plan DIAN 3.1).

    Un contribuyente del SIMPLE no es sujeto de esas retenciones (art. 911 E.T.): son plata a reclamar al cliente.
    La ReteIVA si aplica (casilla 70) y no entra aqui. Solo lectura.
    """
    Retencion = django_apps.get_model("contabilidad", "Retencion")
    Factura = django_apps.get_model("facturas", "Factura")
    facturas = {
        f.id: f
        for f in Factura.objects.filter(
            naturaleza="VENTA", fecha_emision__date__range=(inicio, fin)
        ).only("id", "numero", "receptor_razon_social")
    }
    documentos = []
    total = CERO
    for r in (
        Retencion.objects.filter(
            naturaleza="VENTA",
            tipo__in=("RETEFUENTE", "RETEICA"),
            reversada=False,
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id__in=list(facturas),
        )
        .exclude(monto=CERO)
        .order_by("documento_origen_id", "tipo")
    ):
        f = facturas[r.documento_origen_id]
        documentos.append(
            {
                "factura": f.numero,
                "cliente": f.receptor_razon_social,
                "tipo": r.tipo,
                "monto": _texto(r.monto),
            }
        )
        total += r.monto
    return {"documentos": documentos, "total": total}


def _numero_listado(normalizado: dict[str, Any], respaldo: str = "") -> str:
    """Numero completo de una fila de listado DIAN: el reporte oficial trae «Prefijo» y «Folio» por separado."""
    numero = str(normalizado.get("document_number") or respaldo or "").strip()
    prefijo = str(normalizado.get("prefix") or "").strip()
    if prefijo and not numero.upper().startswith(prefijo.upper()):
        numero = f"{prefijo}{numero}"
    return numero.upper()


def cruce_emitidos_dian(inicio: date, fin: date) -> dict[str, Any] | None:
    """Cruce real de las ventas del bimestre contra el listado «Documentos emitidos» de la DIAN (plan DIAN 2.1).

    Usa la ultima conciliacion DIAN de cobertura COMPLETA cuyo periodo cubre el bimestre y que trae ventas (filas del
    listado emitidas por la empresa). Sin ella devuelve None y el borrador se queda con el aviso de huecos de
    numeracion. Devuelve los numeros que la DIAN trae (`numeros_dian`) y los documentos de venta del bimestre que
    la DIAN tiene y el ERP aun no (`faltan_en_erp`, R1 que hoy siguen sin factura en el ERP).
    """
    Conciliacion = django_apps.get_model("facturas", "ConciliacionDian")
    Factura = django_apps.get_model("facturas", "Factura")
    conc = (
        Conciliacion.objects.filter(
            cobertura="COMPLETA",
            estado="COMPLETADA",
            periodo_inicio__lte=inicio,
            periodo_fin__gte=fin,
            lineas__naturaleza="VENTA",
            lineas__fila__isnull=False,
        )
        .order_by("-created_at")
        .distinct()
        .first()
    )
    if conc is None:
        return None
    numeros_dian: set[str] = set()
    faltan: list[str] = []
    for linea in conc.lineas.filter(naturaleza="VENTA", fila__isnull=False).select_related("fila"):
        normalizado = linea.fila.normalized_data or {}
        numero = _numero_listado(normalizado, (linea.valores_fuente or {}).get("numero") or "")
        if numero:
            numeros_dian.add(numero)
        if linea.regla != "R1":
            continue
        fecha = str((linea.valores_fuente or {}).get("fecha") or "")[:10]
        if not fecha or not (inicio.isoformat() <= fecha <= fin.isoformat()):
            continue
        cufe = normalizado.get("cufe") or ""
        if (cufe and Factura.objects.filter(cufe=cufe).exists()) or (
            numero and Factura.objects.filter(numero__iexact=numero).exists()
        ):
            continue  # ya se cargo despues de conciliar
        faltan.append(numero or linea.identidad)
    return {
        "conciliacion": str(conc.uuid),
        "fecha": timezone.localtime(conc.created_at).date().isoformat(),
        "periodo": [conc.periodo_inicio.isoformat(), conc.periodo_fin.isoformat()],
        "numeros_dian": sorted(numeros_dian),
        "faltan_en_erp": faltan,
    }


def _dato_contador(anio: int, bimestre: int):
    """Datos del contador registrados para el bimestre (DatoContadorF2593) o None."""
    Dato = django_apps.get_model("empresa", "DatoContadorF2593")
    return Dato.objects.filter(anio=anio, periodo=bimestre).order_by("-updated_at").first()


def aportes_pension_sugeridos(anio: int, bimestre: int) -> dict[str, Any] | None:
    """Casilla 45 sugerida: % patronal de pension (plantilla de nomina activa) x salario basico del bimestre.

    None si no hay nominas en el bimestre o la plantilla no define el porcentaje. Es una sugerencia: la casilla
    lleva lo que el empleador pago por PILA en el bimestre, que la persona confirma.
    """
    Devengo = django_apps.get_model("empleados", "Devengo")
    Plantilla = django_apps.get_model("empleados", "PlantillaLiquidacion")
    inicio, fin = rango_bimestre(anio, bimestre)
    agg = Devengo.objects.filter(anulado=False, fecha_pago__range=(inicio, fin)).aggregate(
        n=Count("id"), base=Sum("salario_base")
    )
    if not agg["n"]:
        return None
    plantilla = Plantilla.objects.filter(activa=True, ambito="GENERAL").first()
    pct = (
        (((plantilla.parametros or {}).get("pila") or {}).get("pension_patronal_pct"))
        if plantilla
        else None
    )
    if pct is None:
        return None
    pct = Decimal(str(pct))
    return {
        "valor": _mil((agg["base"] or CERO) * pct / Decimal(100)),
        "porcentaje": pct,
        "base": agg["base"] or CERO,
        "nominas": agg["n"],
    }


def _declarados(anio: int) -> list:
    """F-2593 presentados del ano (el vigente de cada bimestre), en orden."""
    return [d for d in (_f2593_cargado(anio, b) for b in range(1, 7)) if d is not None]


def _palancas(
    c: dict[int, Decimal | None],
    anio: int,
    liq: dict[str, Any],
    sug_tarifa: dict[str, Any] | None,
    sug_pension: dict[str, Any] | None,
    pension_informada: bool,
    tarifa_ica: Decimal | None,
) -> list[dict[str, Any]]:
    """Formas LEGALES de reducir lo que se paga en el bimestre, con su cifra. Son informativas: decide el contador."""
    p: list[dict[str, Any]] = []
    previos = _declarados(anio - 1)

    if c.get(44) is not None:
        disponible = (c[45] or CERO) + (c[46] or CERO)
        if c[44] == CERO:
            pass
        elif c[47] >= c[44]:
            p.append(
                {
                    "tema": "Pension del empleador",
                    "detalle": (
                        f"Los aportes a pension (45 + 46 = {_pesos(disponible)}) cubren todo el componente nacional "
                        f"(44 = {_pesos(c[44])}): el anticipo SIMPLE a pagar queda en 0. Sobran {_pesos(c[48])} "
                        "(casilla 48) para descontar en el siguiente bimestre."
                    ),
                    "valor": _texto(c[48]),
                }
            )
        else:
            p.append(
                {
                    "tema": "Pension del empleador",
                    "detalle": (
                        f"Faltan {_pesos(c[44] - c[47])} de aportes a pension para dejar en 0 el anticipo SIMPLE: "
                        "revise que la casilla 45 tenga toda la PILA del empleador pagada en el bimestre."
                    ),
                    "valor": _texto(c[44] - c[47]),
                }
            )
    if sug_pension and not pension_informada:
        p.append(
            {
                "tema": "Pension del empleador",
                "detalle": (
                    f"La casilla 45 se sugirio desde la nomina ({sug_pension['porcentaje']} % del salario basico de "
                    f"{sug_pension['nominas']} nominas). Confirmela con la PILA pagada en el bimestre: cada peso de "
                    "aporte real que falte aqui se paga de mas en el anticipo cuando la pension no alcanza."
                ),
                "valor": _texto(sug_pension["valor"]),
            }
        )

    if c.get(43):
        ahorro_millon = (
            _mil(Decimal("1000000") * (tarifa_ica or CERO) / MIL) if tarifa_ica else None
        )
        excluido_antes = sum(
            (
                Decimal(
                    str(
                        ((d.detalle or {}).get("ica") or {}).get("excluidos_no_gravados")
                        or (d.valores or {}).get("ingresos_no_constitutivos")
                        or 0
                    )
                )
                for d in previos
            ),
            CERO,
        )
        texto = (
            f"El ICA consolidado (casilla 76 = {_pesos(c[76])}) es lo que se paga del SIMPLE mientras la pension "
            "cubra el componente nacional. Solo se liquida sobre los ingresos gravables en Bogota (casilla 90): "
            "excluir con soporte los ingresos no gravados o de servicios prestados en otro municipio, devoluciones, "
            "exportaciones o venta de activos fijos (casillas 85-89) baja ese pago."
        )
        if ahorro_millon:
            texto += f" Cada $ 1.000.000 excluido ahorra {_pesos(ahorro_millon)}."
        if excluido_antes:
            texto += f" En {anio - 1} se excluyeron {_pesos(excluido_antes)} de la base."
        p.append({"tema": "ICA", "detalle": texto, "valor": _texto(c[43])})

    reteiva_antes = sum(
        (
            Decimal(str((d.valores or {}).get("reteiva_practicada_a_la_empresa") or 0))
            for d in previos
        ),
        CERO,
    )
    if c.get(70):
        p.append(
            {
                "tema": "IVA",
                "detalle": f"La ReteIVA que los clientes le practicaron (casilla 70 = {_pesos(c[70])}) se resta del IVA.",
                "valor": _texto(c[70]),
            }
        )
    elif (c.get(66) or CERO) > CERO:
        p.append(
            {
                "tema": "IVA",
                "detalle": (
                    "No hay ReteIVA registrada en las ventas del bimestre (casilla 70 en 0). Si un cliente le practico "
                    "ReteIVA, registrela en la factura (Retenciones practicadas por el cliente) para descontarla"
                    + (
                        f": en {anio - 1} se descontaron {_pesos(reteiva_antes)} por este concepto."
                        if reteiva_antes
                        else "."
                    )
                ),
                "valor": None,
            }
        )
    indebidas = retenciones_indebidas(liq["fecha_inicio"], liq["fecha_fin"])
    if indebidas["documentos"]:
        p.append(
            {
                "tema": "Retenciones indebidas",
                "detalle": (
                    "Los clientes practicaron ReteFuente/ReteICA a SINTEL, que es del Regimen SIMPLE y no es sujeto "
                    "de esas retenciones (art. 911 E.T.): "
                    + "; ".join(
                        f"{d['cliente']} {d['factura']} {d['tipo']} {_pesos(Decimal(d['monto']))}"
                        for d in indebidas["documentos"]
                    )
                    + f". Total {_pesos(indebidas['total'])}. No se descuentan en el recibo 2593 (la casilla 50 "
                    "solo admite retenciones previas a entrar al SIMPLE, en el B1): pida al cliente el reintegro o "
                    "que reverse la retencion con su certificado. Decide el contador."
                ),
                "valor": _texto(indebidas["total"]),
                "documentos": indebidas["documentos"],
            }
        )
    sin_xml = liq["compras"].get("sin_desglose") or 0
    if sin_xml:
        p.append(
            {
                "tema": "IVA",
                "detalle": (
                    f"{sin_xml} compras del bimestre vienen del listado DIAN sin XML: su IVA no esta en la casilla 67 "
                    "hasta cargar el XML (mas IVA descontable = menos IVA a pagar)."
                ),
                "valor": None,
            }
        )
    ConciliacionDian = django_apps.get_model("facturas", "ConciliacionDian")
    inicio, fin = liq["fecha_inicio"], liq["fecha_fin"]
    if not ConciliacionDian.objects.filter(
        periodo_inicio__lte=inicio, periodo_fin__gte=fin
    ).exists():
        p.append(
            {
                "tema": "IVA",
                "detalle": (
                    "El bimestre no esta conciliado con el listado 'Documentos recibidos' de la DIAN: importelo "
                    "(Facturas > Importar listado DIAN) para encontrar compras con IVA descontable que el ERP no "
                    "tenga."
                ),
                "valor": None,
            }
        )

    if sug_tarifa:
        p.append(
            {
                "tema": "Tarifa SIMPLE",
                "detalle": (
                    f"Ingresos del bimestre = {sug_tarifa['ingresos_uvt']} UVT: tramo de {sug_tarifa['tarifa']} %. "
                    f"Desde {sug_tarifa['hasta_uvt']:.0f} UVT ({_pesos(sug_tarifa['hasta_pesos'])}) la tarifa sube. "
                    "Mientras la pension cubra el componente nacional, la tarifa no cambia lo que se paga en el "
                    "bimestre, pero si el impuesto del ano (F-260)."
                ),
                "valor": None,
            }
        )

    tarde = []
    for d in previos:
        if not d.fecha_pago:
            continue
        _, fin_b = rango_bimestre(d.anio, d.periodo)
        meses = (d.fecha_pago.year - fin_b.year) * 12 + (d.fecha_pago.month - fin_b.month)
        # 4 meses o mas despues del cierre ya supera el plazo del bimestre siguiente; 3 puede estar en plazo.
        if meses >= 4:
            tarde.append(f"B{d.periodo} ({meses} meses)")
    if tarde:
        p.append(
            {
                "tema": "Oportunidad",
                "detalle": (
                    f"En {anio - 1} estos bimestres se pagaron mucho despues de su cierre: {', '.join(tarde)}, con "
                    "intereses en 0 (casillas 54 y 72). Confirme con el contador los vencimientos del calendario "
                    "tributario: un pago fuera de plazo causa intereses de mora (art. 634 E.T.) que se evitan "
                    "pagando a tiempo."
                ),
                "valor": None,
            }
        )
    return p


def borrador_f2593(
    anio: int,
    bimestre: int,
    tarifa_simple: Decimal | None = None,
    tarifa_ica_por_mil: Decimal | None = None,
    componente_ica: Decimal | None = None,
    ingresos_no_constitutivos: Decimal = CERO,
    ingresos_excluidos_ica: Decimal | None = None,
    aportes_pension: Decimal | None = None,
    saldo_favor_simple_anio_anterior: Decimal = CERO,
    saldo_favor_iva_anio_anterior: Decimal = CERO,
    iva_descontable: Decimal | None = None,
    tarifas_ica: dict[str, Decimal] | None = None,
    _profundidad: int = 0,
) -> dict[str, Any]:
    """Borrador del F-2593 del bimestre, alineado con los seis F-2593 que SINTEL presento en 2025.

    Lo que no informa el contador se SUGIERE con su fuente (nunca se inventa): tarifa SIMPLE del tramo en UVT,
    tarifa ICA del ultimo F-2593 presentado y aportes a pension desde la nomina. Los arrastres (46, 51, 69) salen
    del F-2593 anterior presentado; si no esta cargado, se calcula ese bimestre (encadenado, rotulado "calculado").
    """
    inicio, fin = rango_bimestre(anio, bimestre)
    liq = liquidacion_periodo(inicio, fin, tarifa_simple)
    ingresos = liq["ventas"]["base_neta"]

    sug_tarifa = tarifa_sugerida(anio, _mil(ingresos))
    tarifa = (
        tarifa_simple
        if tarifa_simple is not None
        else (sug_tarifa["tarifa"] if sug_tarifa else None)
    )
    ica_reportada = TARIFA_ICA_REPORTADA_POR_ANIO.get(anio) if tarifa_ica_por_mil is None else None
    ica_presentada, dec_ica = (
        tarifa_ica_presentada()
        if tarifa_ica_por_mil is None and ica_reportada is None
        else (None, None)
    )
    tarifa_ica = (
        tarifa_ica_por_mil
        if tarifa_ica_por_mil is not None
        else (ica_reportada if ica_reportada is not None else ica_presentada)
    )
    # Datos del contador registrados para el bimestre (PILA, tarifas ICA por municipio): mandan sobre las
    # sugerencias, pero no sobre lo que llega como parametro.
    dato = _dato_contador(anio, bimestre)
    pension_dato = dato.aportes_pension if dato and aportes_pension is None else None
    if pension_dato is not None:
        aportes_pension = pension_dato
    sug_pension = aportes_pension_sugeridos(anio, bimestre) if aportes_pension is None else None
    pension = (
        aportes_pension
        if aportes_pension is not None
        else (sug_pension["valor"] if sug_pension else CERO)
    )

    # Hoja 2 por municipio: el ICA de cada venta va al municipio donde se presto el servicio.
    # La tarifa ICA consolidada de un municipio es anual: si no esta en el dato de este bimestre, se toma de otro
    # bimestre del mismo ano donde el contador ya la registro (plan DIAN 2.3).
    tarifas = {}
    for otro in (
        django_apps.get_model("empresa", "DatoContadorF2593")
        .objects.filter(anio=anio)
        .exclude(periodo=bimestre)
        .order_by("periodo")
    ):
        tarifas.update(otro.tarifas_ica or {})
    tarifas.update((dato.tarifas_ica if dato else {}) or {})
    tarifas.update(tarifas_ica or {})
    propio = municipio_empresa()
    por_muni = liq["ventas"].get("por_municipio") or {}
    hoja2 = None
    if any(cod != propio for cod in por_muni):
        hoja2 = []
        completo = True
        for cod, ing in por_muni.items():
            ing_m = _mil(ing)
            if cod == propio:
                excl = _mil(
                    ingresos_excluidos_ica
                    if ingresos_excluidos_ica is not None
                    else ingresos_no_constitutivos
                )
            else:
                excl = CERO
            grav = max(ing_m - excl, CERO)
            t = tarifas.get(cod)
            if t not in (None, ""):
                t, fuente_t = Decimal(str(t)), "dato del contador"
            elif cod == propio and tarifa_ica is not None:
                t, fuente_t = Decimal(str(tarifa_ica)), "tarifa del ano"
            else:
                t, fuente_t = None, "FALTA: verla en MUISCA al agregar el municipio"
            imp = _mil(grav * t / MIL) if t is not None else None
            completo = completo and imp is not None
            hoja2.append(
                {
                    "codigo": cod,
                    "municipio": MUNICIPIOS.get(cod, cod),
                    "ingresos": ing_m,
                    "excluidos": excl,
                    "gravables": grav,
                    "tarifa": t,
                    "fuente_tarifa": fuente_t,
                    "impuesto": imp,
                }
            )
        if componente_ica is None:
            componente_ica = sum((h["impuesto"] for h in hoja2), CERO) if completo else None
        # sin todas las tarifas no se calcula el ICA (ni lo que depende de el): no se adivina
        tarifa_ica_entrada = None
    else:
        tarifa_ica_entrada = tarifa_ica

    p_anio, p_bim = (anio, bimestre - 1) if bimestre > 1 else (anio - 1, 6)
    ya_cargado = _f2593_cargado(anio, bimestre)
    # Instructivo oficial del 2593 (casillas 46, 51 y 69): los excedentes vienen del bimestre anterior DEL MISMO
    # ANO GRAVABLE. En el bimestre 1 no se arrastra nada del ano anterior (MUISCA bloquea la 46 en 0).
    previo = _f2593_cargado(p_anio, p_bim) if p_anio == anio else None
    if p_anio < anio:
        vp, anterior, fuente_arrastre = {}, None, "PRIMER_BIMESTRE"
    elif previo:
        vp = previo.valores or {}
        anterior = f"F-2593 {previo.anio} bimestre {previo.periodo} presentado"
        fuente_arrastre = "PRESENTADO"
    elif _profundidad < MAX_ENCADENADO and p_anio >= ANIO_MIN_ENCADENADO:
        calculado = borrador_f2593(p_anio, p_bim, _profundidad=_profundidad + 1)
        vp = calculado["_arrastres_valores"]
        anterior = f"F-2593 {p_anio} bimestre {p_bim} CALCULADO por el ERP (no presentado)"
        fuente_arrastre = "CALCULADO"
    else:
        vp, anterior, fuente_arrastre = {}, None, "NINGUNO"

    descontable = liq["compras"]["iva_neto"] if iva_descontable is None else iva_descontable
    entradas = {
        "ingresos_brutos": ingresos,
        "ingresos_no_constitutivos": ingresos_no_constitutivos,
        "ingresos_excluidos_ica": ingresos_excluidos_ica,
        "tarifa": tarifa,
        "tarifa_ica_por_mil": tarifa_ica_entrada,
        "componente_ica": componente_ica,
        "aportes_pension": pension,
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
    if hoja2:
        fila_propia = next((h for h in hoja2 if h["codigo"] == propio), None)
        casillas[84] = fila_propia["ingresos"] if fila_propia else CERO
        casillas[88] = fila_propia["excluidos"] if fila_propia else CERO
        casillas[90] = fila_propia["gravables"] if fila_propia else CERO

    sin_anterior = (
        "0: bimestre 1, la casilla solo toma el bimestre anterior del mismo ano (instructivo oficial)"
        if fuente_arrastre == "PRIMER_BIMESTRE"
        else "Sin F-2593 del bimestre anterior (ni presentado ni calculable): 0"
    )
    if tarifa_simple is not None:
        origen_36 = "Dato del contador"
    elif sug_tarifa:
        origen_36 = (
            f"Sugerida: ingresos del bimestre = {sug_tarifa['ingresos_uvt']} UVT (UVT {anio} = "
            f"{_pesos(sug_tarifa['uvt'])}), tramo {sug_tarifa['desde_uvt']:.0f}-{sug_tarifa['hasta_uvt']:.0f} UVT del "
            f"grupo 2 = {sug_tarifa['tarifa']} %, la que liquido MUISCA en los F-2593 de 2025. Confirmar con el contador"
        )
    else:
        origen_36 = (
            "Falta: los ingresos caen en un tramo no visto en un F-2593 presentado (o el ano no tiene UVT "
            "registrada); la tarifa la define el contador"
        )
    if hoja2:
        origen_43 = (
            "Suma del ICA de la hoja 2 por municipio (cada venta en el municipio donde se presto el servicio)"
            if casillas[43] is not None
            else "Falta la tarifa ICA de algun municipio de la hoja 2: verla en MUISCA al agregarlo"
        )
    elif componente_ica is not None:
        origen_43 = "Dato del contador"
    elif tarifa_ica_por_mil is not None:
        origen_43 = f"90 x {tarifa_ica_por_mil} por mil (dato del contador)"
    elif ica_reportada is not None:
        origen_43 = (
            f"90 x {ica_reportada} por mil: la tarifa que el municipio reporto a la DIAN para {anio} (CIIU 8020, "
            "Bogota); MUISCA la aplica en la hoja 2 y no deja cambiarla"
        )
    elif ica_presentada is not None:
        origen_43 = (
            f"90 x {ica_presentada} por mil: la tarifa del F-2593 {dec_ica.anio} bimestre {dec_ica.periodo} "
            "presentado (CIIU y municipio en la hoja 2). Confirmar con el contador"
        )
    else:
        origen_43 = "Falta la tarifa ICA (por mil): la define el contador"
    if pension_dato is not None:
        origen_45 = (
            f"Dato del contador registrado para el bimestre (PILA del empleador): {dato.fuente}"
        )
    elif aportes_pension is not None:
        origen_45 = (
            "Dato del contador (aportes del empleador pagados en el bimestre, segun la PILA)"
        )
    elif sug_pension:
        origen_45 = (
            f"Sugerido desde nomina: {sug_pension['porcentaje']} % (plantilla de nomina activa) x salario basico de "
            f"{sug_pension['nominas']} nominas del bimestre ({_pesos(sug_pension['base'])}). Confirmar con la PILA"
        )
    else:
        origen_45 = "Sin nomina en el ERP para el bimestre: 0 (ponga lo que el empleador pago segun la PILA)"
    origen = {
        36: origen_36,
        39: "ERP: base de las ventas aceptadas del bimestre (las notas credito restan)",
        40: "Dato del contador",
        41: "39 - 40",
        42: "41 x tarifa (36)",
        43: origen_43,
        44: "42 - 43",
        45: origen_45,
        46: f"Casilla 48 del {anterior}" if anterior else sin_anterior,
        47: "El menor entre 45 + 46 y 44",
        48: "45 + 46 - 47",
        49: "44 - 47",
        50: "0: SINTEL ya pertenece al SIMPLE",
        51: f"Casilla 57 del {anterior}" if anterior else sin_anterior,
        52: "Dato del contador",
        53: "49 - 50 - 51 - 52 (si es positivo)",
        54: "0: si se presenta tarde, el contador calcula los intereses",
        55: "0",
        56: "53 + 54 - 55",
        57: "Excedente si 50 + 51 + 52 supera 49",
        66: "ERP: IVA de las ventas aceptadas del bimestre (las notas credito restan)",
        67: (
            "ERP: IVA de las compras aceptadas (todo es descontable, decision de la gerencia 2026-12-03)"
            if iva_descontable is None
            else "Dato del contador"
        ),
        68: "Dato del contador",
        69: f"Casilla 75 del {anterior}" if anterior else sin_anterior,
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
        84: "= 39 (ingresos brutos del bimestre en Bogota)",
        88: (
            "Dato del contador (ingresos no gravados en Bogota, de otro municipio, devoluciones, exportaciones, activos fijos)"
            if ingresos_excluidos_ica is not None
            else "= 40 (no se informo una exclusion de ICA distinta)"
        ),
        90: "84 - 88",
    }
    if hoja2:
        origen[84] = (
            f"Ingresos prestados en {MUNICIPIOS.get(propio, propio)} (municipio de la empresa)"
        )
        origen[90] = (
            "84 - 88 del municipio de la empresa (los demas municipios van en su propia hoja 2)"
        )
    secciones = [
        {
            "titulo": titulo,
            "casillas": [
                {
                    "casilla": n,
                    "concepto": CONCEPTOS_F2593[n],
                    "valor": (
                        (None if casillas[n] is None else f"{casillas[n]}")
                        if n == 36
                        else _texto(casillas[n])
                    ),
                    "origen": origen[n],
                }
                for n in numeros
            ],
        }
        for titulo, numeros in SECCIONES_F2593
    ]

    total = None
    if all(casillas[n] is not None for n in (76, 77, 78, 79)):
        total = casillas[76] + casillas[77] + casillas[78] + casillas[79]

    if hoja2:
        filas_h2 = []
        for h in hoja2:
            nombre = h["municipio"]
            filas_h2 += [
                {
                    "casilla": 84,
                    "concepto": f"{nombre}: ingresos brutos bimestrales en este municipio",
                    "valor": _texto(h["ingresos"]),
                    "origen": "ERP: ventas con municipio de prestacion "
                    + h["codigo"]
                    + (" (vacio = municipio de la empresa)" if h["codigo"] == propio else ""),
                },
                {
                    "casilla": 90,
                    "concepto": f"{nombre}: total ingresos gravables en este municipio",
                    "valor": _texto(h["gravables"]),
                    "origen": "84 - exclusiones (85 a 89)",
                },
                {
                    "casilla": 93,
                    "concepto": f"{nombre}: tarifa (por mil)",
                    "valor": None if h["tarifa"] is None else f"{h['tarifa']}",
                    "origen": h["fuente_tarifa"],
                },
                {
                    "casilla": 94,
                    "concepto": f"{nombre}: impuesto",
                    "valor": _texto(h["impuesto"]),
                    "origen": "90 x 93 / 1000",
                },
            ]
        secciones.append({"titulo": "Hoja 2: ICA por municipio o distrito", "casillas": filas_h2})

    avisos = [AVISO_NO_PRESENTA, AVISO_REDONDEO]
    if hoja2:
        faltan = [h["municipio"] for h in hoja2 if h["tarifa"] is None]
        avisos.append(
            "El ICA se reparte por municipio de prestacion: "
            + ", ".join(f"{h['municipio']} {_pesos(h['ingresos'])}" for h in hoja2)
            + ". En MUISCA, agregue cada municipio en la hoja 2 («Agregue Municipio») con sus ingresos."
        )
        if faltan:
            avisos.append(
                f"Falta la tarifa ICA de {', '.join(faltan)}: MUISCA la muestra al agregar el municipio (casilla 93); "
                "registrela en los datos del contador del bimestre para completar el borrador."
            )
    if casillas[36] is None:
        avisos.append(
            "Sin tarifa SIMPLE no se calculan el anticipo ni las casillas que dependen de el: los ingresos del "
            "bimestre caen en un tramo que ningun F-2593 presentado ha mostrado. La tarifa la define el contador."
        )
    elif tarifa_simple is None:
        avisos.append(
            f"La tarifa SIMPLE ({casillas[36]} %) es sugerida por el tramo de ingresos en UVT: confirmela con el "
            "contador antes de digitarla."
        )
    if casillas[43] is None:
        avisos.append(
            "Sin tarifa ICA (por mil) no se calculan el componente ICA ni las casillas que dependen de el "
            "(44, 47 a 49, 53, 56, 57, 76, 77). En los seis F-2593 de 2025 se declaro 12 por mil y en 2026 MUISCA "
            "aplica 16 por mil (CIIU 8020, Bogota)."
        )
    elif casillas[42] is not None and casillas[43] > casillas[42]:
        avisos.append(
            "El componente ICA supera el anticipo SIMPLE: revise la tarifa ICA con el contador."
        )
    if fuente_arrastre == "CALCULADO":
        avisos.append(
            f"Los arrastres (casillas 46, 51 y 69) salen del {anterior}: cargue los F-2593 presentados en "
            "'Declaraciones presentadas' para que se tomen de lo realmente declarado."
        )
    elif fuente_arrastre == "NINGUNO":
        avisos.append(
            "No hay F-2593 del bimestre anterior (ni presentado ni calculable): los arrastres (casillas 46, 51 y "
            "69) quedan en 0. Cargue ese formulario en 'Declaraciones presentadas' para que se tomen solos."
        )
    if fuente_arrastre == "PRIMER_BIMESTRE":
        avisos.append(
            "Bimestre 1: por el instructivo del 2593 las casillas 46, 51 y 69 solo toman el bimestre anterior del mismo "
            "ano, asi que van en 0. Lo que si aplica solo en el bimestre 1: la 50 (retenciones anteriores a entrar al "
            "SIMPLE) y la 68 (saldo a favor del F-300 del ano anterior no devuelto ni compensado). Revise con el "
            "contador si hay saldo a favor del F-300 o del F-260 (casilla 52) para descontar."
        )
    if ya_cargado:
        avisos.append(
            f"Ya hay un F-2593 cargado para este bimestre (formulario {ya_cargado.numero_formulario}): este "
            "borrador sirve solo para comparar."
        )
    if aportes_pension is None and not sug_pension:
        avisos.append(
            "Aportes a pensiones (casilla 45) en 0: si hubo nomina en el bimestre, ponga lo que el empleador pago "
            "segun la PILA."
        )
    # El aviso "Sin tarifa del Simple..." de la liquidacion no aplica si el borrador ya tiene tarifa (dato o
    # sugerida): se contradecia con la casilla 36.
    avisos.extend(
        a
        for a in liq["avisos"][2:]
        if a and not (casillas[36] is not None and a.startswith("Sin tarifa del Simple"))
    )

    comparacion = None
    if ya_cargado:
        vd = ya_cargado.valores or {}
        comparacion = []
        for n, clave in CLAVE_PRESENTADO.items():
            if clave not in vd:
                continue
            erp = casillas.get(n)
            dian = Decimal(str(vd[clave]))
            comparacion.append(
                {
                    "casilla": n,
                    "concepto": CONCEPTOS_F2593[n],
                    "erp": _texto(erp),
                    "presentado": _texto(dian),
                    "diferencia": None if erp is None else _texto(erp - dian),
                }
            )

    palancas = (
        []
        if _profundidad
        else _palancas(
            casillas, anio, liq, sug_tarifa, sug_pension, aportes_pension is not None, tarifa_ica
        )
    )

    # Bloqueos (plan DIAN 1.2/1.3): lo que impide presentar el recibo sin antes resolverlo.
    bloqueos = []
    if liq["ventas"].get("modalidad_por_revisar"):
        bloqueos.append(
            "Facturas de venta con la modalidad del IVA por confirmar (AIU o normal): "
            + ", ".join(liq["ventas"]["modalidad_por_revisar"])
        )
    sin_muni = liq["ventas"].get("sin_municipio_prestacion") or []
    if sin_muni:
        avisos_municipio = (
            f"{len(sin_muni)} facturas de venta sin municipio de prestacion ({', '.join(sin_muni[:8])}"
            f"{'...' if len(sin_muni) > 8 else ''}): se asignan al municipio de la empresa sin evidencia; "
            "la base ICA por municipio (casillas 84-94) debe sustentarse con contrato o acta."
        )
    else:
        avisos_municipio = None
    for nombre_lado in ("ventas", "compras"):
        if liq[nombre_lado].get("sin_desglose"):
            bloqueos.append(
                f"{liq[nombre_lado]['sin_desglose']} facturas de {nombre_lado} vienen de un listado DIAN sin base ni IVA"
            )
    huecos = huecos_numeracion_ventas(inicio, fin)
    cruce = cruce_emitidos_dian(inicio, fin)
    if cruce is not None:
        if cruce["faltan_en_erp"]:
            bloqueos.append(
                "La DIAN tiene ventas del bimestre que faltan en el ERP (listado de emitidos, conciliacion del "
                f"{cruce['fecha']}): "
                + ", ".join(cruce["faltan_en_erp"])
                + " (cargar su XML en Facturas)"
            )
        ausentes = [h for h in huecos if h not in cruce["numeros_dian"]]
        if ausentes:
            avisos.append(
                "Consecutivos sin usar segun el listado completo de emitidos de la DIAN (conciliacion del "
                f"{cruce['fecha']}): " + ", ".join(ausentes) + "; no se cuentan como ventas"
            )
        huecos = []  # el cruce real reemplaza la sospecha por hueco de numeracion
    if huecos:
        bloqueos.append(
            "Consecutivos de venta que faltan en el ERP y pueden ser de este bimestre: "
            + ", ".join(huecos)
            + " (verificarlos en «Documentos emitidos» de la DIAN)"
        )
    activos = activos_vendidos(inicio, fin)
    if activos["incompletos"]:
        bloqueos.append(
            "Activos fijos marcados como vendidos sin fecha de venta, valor o fecha de adquisicion: "
            + ", ".join(a["codigo"] for a in activos["incompletos"])
            + " (completarlos en Inventario para saber si van en la casilla 87 o 37)"
        )
    if activos["ganancia_ocasional"]:
        bloqueos.append(
            "Venta de activos fijos poseidos 2 anos o mas (ganancia ocasional, casillas 37 y 106 de la hoja 2): "
            + ", ".join(
                f"{a['codigo']} {_pesos(Decimal(a['valor_venta']))}"
                for a in activos["ganancia_ocasional"]
            )
            + "; el contador define el valor y si sale de los ingresos de la casilla 39"
        )
    if activos["casilla_87"] and not _profundidad:
        total_87 = sum((Decimal(a["valor_venta"]) for a in activos["casilla_87"]), CERO)
        palancas.append(
            {
                "tema": "ICA",
                "detalle": (
                    f"Venta de activos fijos poseidos menos de 2 anos en el bimestre ({_pesos(total_87)}: "
                    + ", ".join(a["codigo"] for a in activos["casilla_87"])
                    + "). Si esa venta esta facturada (va en los ingresos de la casilla 84), se excluye de la base "
                    "del ICA en la casilla 87: informela como exclusion del ICA con su soporte."
                ),
                "valor": _texto(total_87),
            }
        )
    if hoja2 and any(h["tarifa"] is None for h in hoja2):
        bloqueos.append(
            "Falta la tarifa ICA de: "
            + ", ".join(h["municipio"] for h in hoja2 if h["tarifa"] is None)
        )
    if previo and not _profundidad:
        recalculo = borrador_f2593(p_anio, p_bim, _profundidad=_profundidad + 1)[
            "_arrastres_valores"
        ]
        for cas, clave in (
            (48, "exceso_aportes_pension"),
            (57, "excedente_anticipo"),
            (75, "excedente_iva"),
        ):
            presentado = Decimal(str((previo.valores or {}).get(clave) or 0))
            erp = recalculo.get(clave)
            if erp is not None and abs(presentado - erp) > Decimal("1000"):
                bloqueos.append(
                    f"Arrastre: el F-2593 {p_anio}-B{p_bim} presentado dice {_pesos(presentado)} en la casilla {cas} y el "
                    f"ERP recalcula {_pesos(erp)}; revise el bimestre anterior (posible correccion) antes de presentar"
                )
    avisos = [f"BLOQUEO: {b}" for b in bloqueos] + avisos
    if avisos_municipio:
        avisos.append(avisos_municipio)

    # Vencimiento y mora (plan DIAN 2.4): la mora real corre con la fecha de hoy, no con la del ejercicio.
    cabecera = _cabecera()
    vence = vencimiento_f2593(anio, bimestre, cabecera["nit"])
    hoy = timezone.localdate()
    dias_mora = (hoy - vence).days if vence and hoy > vence and not ya_cargado else 0
    limite_mes = limite_un_mes_calendario(vence) if vence else None
    supera_un_mes = bool(dias_mora and limite_mes and hoy > limite_mes)
    if dias_mora:
        if supera_un_mes:
            riesgo = (
                f"El retardo ya supera un mes calendario (limite {limite_mes.isoformat()}): es la causal de exclusion del "
                "art. 914 E.T. Segun el Concepto DIAN 20261/2026 la exclusion no es automatica (exige acto administrativo "
                "motivado y valorar la fuerza mayor probada); consulte al contador y presente y pague cuanto antes."
            )
        else:
            riesgo = (
                f"Aun puede sanearse: presente y pague el mismo dia antes del {limite_mes.isoformat()} "
                "(un mes calendario, art. 914 E.T.)."
            )
        avisos.insert(
            len(bloqueos),
            f"Vencido el {vence.isoformat()} ({dias_mora} dias de mora): MUISCA liquida los intereses al presentar "
            f"(casillas 54 y 72). {riesgo} Confirme con el contador la sancion por extemporaneidad.",
        )
    elif vence is None and not _profundidad:
        avisos.append(
            f"Sin calendario de vencimientos {anio} en el ERP: confirme la fecha limite con el contador."
        )

    resultado = {
        "_arrastres_valores": {
            "exceso_aportes_pension": casillas.get(48),
            "excedente_anticipo": casillas.get(57),
            "excedente_iva": casillas.get(75),
        },
        "arrastres": {
            "fuente": fuente_arrastre,
            "desde": anterior,
            "casilla_46": _texto(casillas.get(46)),
            "casilla_51": _texto(casillas.get(51)),
            "casilla_69": _texto(casillas.get(69)),
        },
        "sugerencias": {
            "tarifa_simple": (
                {
                    "tarifa": f"{sug_tarifa['tarifa']}",
                    "ingresos_uvt": f"{sug_tarifa['ingresos_uvt']}",
                    "uvt": _texto(sug_tarifa["uvt"]),
                    "tramo_hasta_pesos": _texto(sug_tarifa["hasta_pesos"]),
                }
                if sug_tarifa
                else None
            ),
            "tarifa_ica_por_mil": (
                f"{ica_reportada}"
                if ica_reportada is not None
                else (f"{ica_presentada}" if ica_presentada is not None else None)
            ),
            "aportes_pension": _texto(sug_pension["valor"]) if sug_pension else None,
        },
        "palancas": palancas,
        "comparacion_presentado": comparacion,
        "formulario": "F-2593",
        "anio": anio,
        "periodo": bimestre,
        "fecha_inicio": inicio.isoformat(),
        "fecha_fin": fin.isoformat(),
        "cabecera": cabecera,
        "vencimiento": {
            "fecha": vence.isoformat() if vence else None,
            "dias_mora": dias_mora,
            "limite_un_mes": limite_mes.isoformat() if limite_mes else None,
            "supera_un_mes": supera_un_mes,
            "presentado": bool(ya_cargado),
        },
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
        "bloqueos": bloqueos,
        "fuentes": {
            "ventas": liq["ventas"].get("documentos", []),
            "compras": len(liq["compras"].get("documentos", [])),
            "municipios": {h["municipio"]: _texto(h["ingresos"]) for h in (hoja2 or [])},
            "activos_vendidos": activos,
            "emitidos_dian": cruce,
        },
    }
    if not _profundidad:
        resultado.pop("_arrastres_valores")  # solo lo usa el encadenado de arrastres
    return resultado


def _bimestre_exacto(fecha_inicio: date, fecha_fin: date) -> tuple[int, int] | None:
    """(anio, bimestre) si el rango es exactamente un bimestre calendario; si no, None."""
    if fecha_inicio.day != 1 or fecha_inicio.month % 2 == 0:
        return None
    bimestre = (fecha_inicio.month + 1) // 2
    if rango_bimestre(fecha_inicio.year, bimestre) != (fecha_inicio, fecha_fin):
        return None
    return fecha_inicio.year, bimestre


def liquidacion_alineada(
    fecha_inicio: date, fecha_fin: date, tarifa_simple: Decimal | None = None, **parametros: Any
) -> dict[str, Any]:
    """Liquidacion del periodo y, si el rango es un bimestre, el F-2593 alineado con lo presentado.

    El bloque `simple_bimestral` usa el mismo calculo que el borrador (`borrador_f2593`): una sola formula para
    las dos pestanas del modulo DIAN.
    """
    resultado = liquidacion_periodo(fecha_inicio, fecha_fin, tarifa_simple)
    bimestre = _bimestre_exacto(fecha_inicio, fecha_fin)
    resultado["simple_bimestral"] = None
    if bimestre:
        resultado["simple_bimestral"] = borrador_f2593(
            bimestre[0],
            bimestre[1],
            tarifa_simple=tarifa_simple,
            **{k: v for k, v in parametros.items() if v is not None},
        )
        sugerida = resultado["simple_bimestral"]["sugerencias"]["tarifa_simple"]
        resultado["simple"]["tarifa_sugerida"] = sugerida["tarifa"] if sugerida else None
    return resultado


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
