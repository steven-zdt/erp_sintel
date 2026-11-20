"""
Lector del formulario 2593 (recibo oficial de pago del anticipo bimestral del Regimen Simple) en PDF.

El PDF de la DIAN no trae campos de formulario: las casillas son texto suelto en una rejilla. Cada valor de la
columna derecha se asigna por su fila (la rejilla va cada 12 pt desde "Ingresos brutos"). Las filas sin etiqueta
legible no se nombran: se devuelven en `filas_sin_nombre` en vez de adivinar su significado.

Salida: dict con fechas ISO y valores como cadenas decimales, mas `advertencias` con las verificaciones
aritmeticas que no cuadraron. Lo que no aparece en el PDF queda vacio.
"""

from __future__ import annotations

import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .contracts import FormularioNoSoportadoError, PdfInvalidoError, PdfSinTextoError

FILA_INICIAL_Y = 519.8  # coordenada (pdfminer) de la fila "Ingresos brutos"
PASO = 12.0
X_VALORES = 540.0  # los valores de la columna derecha empiezan despues de esta x

# fila -> nombre. La fila 0 es "Ingresos brutos"; las demas se verificaron contra las etiquetas del formulario y
# la aritmetica (netos = brutos - no constitutivos, anticipo = nacional + ICA, etc.).
FILAS: dict[int, str] = {
    0: "ingresos_brutos",
    1: "ingresos_no_constitutivos",
    2: "ingresos_netos",
    3: "anticipo_simple",
    4: "anticipo_componente_ica",
    5: "anticipo_componente_nacional",
    6: "aportes_pension_pagados",
    7: "excedente_aportes_bimestre_anterior",
    8: "aportes_pension_limitados",
    9: "exceso_aportes_pension",
    10: "anticipo_neto",
    11: "retenciones_previas_al_simple",
    12: "excedente_anticipo_bimestre_anterior",
    13: "saldo_favor_simple_anio_anterior",
    14: "saldo_anticipo",
    15: "intereses_anticipo",
    16: "pagos_anteriores_anticipo",
    17: "total_pagar_anticipo",
    18: "excedente_anticipo",
    27: "iva_generado",
    28: "iva_descontable",
    29: "saldo_favor_iva_anio_anterior",
    30: "excedente_iva_bimestre_anterior",
    31: "reteiva_practicada_a_la_empresa",
    32: "saldo_iva",
    33: "intereses_iva",
    34: "pagos_anteriores_iva",
    35: "total_pagar_iva",
    36: "excedente_iva",
    37: "valor_a_pagar_ica",
    # Valores a pagar 77-79 (casilla = 39 + fila), comprobado contra las etiquetas del PDF y la aritmetica:
    # 77 = total a pagar anticipo (56), 79 = total a pagar IVA (74). Antes iban a `filas_sin_nombre`.
    38: "valor_a_pagar_anticipo",
    39: "valor_a_pagar_consumo",
    40: "valor_a_pagar_iva",
}
FILA_MAX = 41  # la fila 41 (sin etiqueta) va a `filas_sin_nombre`

# Hoja 2 (componente ICA consolidado por municipio): rejilla de 12 pt en la columna derecha (x >= X_VALORES).
# Casillas 84-90 desde y=555.8 y 95-105 desde y=279.8; verificado con los seis F-2593 de 2025 (B6: 88 = 22.671.000,
# 90 = 29.147.000, 99 = 350.000).
ICA_BASE_Y = 555.8
ICA_BASE: dict[int, str] = {
    0: "ingresos_brutos_municipio",  # 84
    1: "devoluciones",  # 85
    2: "exportaciones",  # 86
    3: "venta_activos_fijos",  # 87
    4: "excluidos_no_gravados",  # 88
    5: "exentos",  # 89
    6: "ingresos_gravables",  # 90
}
ICA_PAGO_Y = 279.8
ICA_PAGO: dict[int, str] = {
    0: "impuesto_ica",  # 95
    1: "exencion",  # 96
    2: "saldo_a_cargo",  # 97
    3: "otros_beneficios",  # 98
    4: "componente_ica",  # 99
    5: "retenciones_ica_previas",  # 100
    6: "saldo_componente_ica",  # 101
    7: "intereses_ica",  # 102
    8: "pagos_anteriores_ica",  # 103
    9: "saldo_a_pagar_ica",  # 104
    10: "saldo_a_favor_ica",  # 105
}


def _numero(texto: str) -> Decimal | None:
    limpio = texto.replace(",", "").replace(" ", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", limpio):
        return None
    try:
        return Decimal(limpio)
    except InvalidOperation:
        return None


def _entero(texto: str) -> str:
    return re.sub(r"\s", "", texto)


def _cadena(valor: Decimal) -> str:
    return f"{valor:.2f}"


def _lineas(contenido: bytes) -> list[list[tuple[float, float, str]]]:
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextContainer, LTTextLine

    if not contenido.lstrip().startswith(b"%PDF"):
        raise PdfInvalidoError("el archivo no es un PDF")
    try:
        paginas = list(extract_pages(io.BytesIO(contenido), laparams=LAParams()))
    except Exception as exc:  # noqa: BLE001 - pdfminer lanza tipos muy distintos ante un PDF danado
        raise PdfInvalidoError("no se pudo abrir el PDF") from exc
    salida = []
    for pagina in paginas:
        lineas = []
        for caja in pagina:
            if isinstance(caja, LTTextContainer):
                for linea in caja:
                    if isinstance(linea, LTTextLine):
                        texto = linea.get_text().strip()
                        if texto:
                            lineas.append((linea.x0, linea.y0, texto))
        salida.append(lineas)
    return salida


def _es_f2593(contenido: bytes) -> bool:
    """Las etiquetas del formulario solo las ve pypdf (pdfminer entrega unicamente los valores)."""
    from pypdf import PdfReader

    try:
        texto = " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(contenido)).pages)
    except Exception:  # noqa: BLE001 - un PDF danado no es un 2593
        return False
    texto = re.sub(r"\s+", " ", texto)
    return all(
        m in texto
        for m in (
            "Anticipo SIMPLE",
            "No. Recibo 2593 anterior",
            "Impuesto sobre las ventas generado en el bimestre",
        )
    )


def _fecha(texto: str) -> str:
    digitos = re.sub(r"\D", "", texto)
    if len(digitos) != 8:
        return ""
    try:
        return date(int(digitos[:4]), int(digitos[4:6]), int(digitos[6:])).isoformat()
    except ValueError:
        return ""


def leer_f2593(contenido: bytes) -> dict[str, Any]:
    paginas = _lineas(contenido)
    todo = " ".join(t for p in paginas for _, _, t in p)
    if len(re.sub(r"\s", "", todo)) < 200:
        raise PdfSinTextoError("el PDF no tiene texto legible")
    if not _es_f2593(contenido):
        raise FormularioNoSoportadoError(
            "el PDF no es un formulario 2593 (anticipo bimestral del Regimen Simple)"
        )
    p0 = paginas[0]

    def cerca(x_min: float, x_max: float, y: float) -> str:
        c = [t for x, yy, t in p0 if x_min <= x <= x_max and abs(yy - y) <= 2.5]
        return c[0] if c else ""

    anio = _entero(cerca(40, 120, 720.9))
    periodo = _entero(cerca(160, 200, 719.9))
    numero_formulario = _entero(cerca(440, 560, 708.4))
    nit = _entero(cerca(30, 160, 613.8))
    razon_social = cerca(30, 160, 591.8)
    tarifa = cerca(100, 140, 531.8)
    recibo_490 = _entero(cerca(240, 300, 24.8))
    digitos = sorted((x, t) for x, y, t in p0 if x >= 450 and abs(y - 24.9) <= 2.5)
    fecha_490 = _fecha("".join(t for _, t in digitos))

    valores: dict[str, str] = {}
    sin_nombre: dict[str, str] = {}
    for x, y, texto in p0:
        if x < X_VALORES:
            continue
        fila = round((FILA_INICIAL_Y - y) / PASO)
        if not (0 <= fila <= FILA_MAX) or abs((FILA_INICIAL_Y - y) - fila * PASO) > 2.5:
            continue
        numero = _numero(texto)
        if numero is None:
            continue
        if fila in FILAS:
            valores[FILAS[fila]] = _cadena(numero)
        elif fila > 40:
            sin_nombre[f"fila_{fila}"] = _cadena(numero)

    ica: dict[str, Any] = {}
    if len(paginas) > 1:
        p1 = paginas[1]
        ica = {
            "municipio_codigo": next(
                (t for x, y, t in p1 if re.fullmatch(r"\d{5}", t) and x > 550), ""
            ),
            "ciiu": next((t for x, y, t in p1 if re.fullmatch(r"\d{4}", t) and 100 < x < 400), ""),
            "tarifa_por_mil": next(
                (
                    t
                    for x, y, t in p1
                    if re.fullmatch(r"\d{1,2}(\.\d+)?", t) and 390 < x < 430 and y < 500
                ),
                "",
            ),
        }
        ica.update(_hoja_ica(p1))

    advertencias = _verificar(valores, tarifa)
    if ica.get("componente_ica") and valores.get("anticipo_componente_ica"):
        if Decimal(ica["componente_ica"]) != Decimal(valores["anticipo_componente_ica"]):
            advertencias.append("Casilla 99 (hoja 2) distinta de la casilla 43 (hoja 1).")
    if ica.get("ingresos_gravables") and ica.get("ingresos_brutos_municipio"):
        excluido = sum(
            (
                Decimal(ica.get(k, "0"))
                for k in (
                    "devoluciones",
                    "exportaciones",
                    "venta_activos_fijos",
                    "excluidos_no_gravados",
                    "exentos",
                )
            ),
            Decimal("0"),
        )
        if Decimal(ica["ingresos_brutos_municipio"]) - excluido != Decimal(
            ica["ingresos_gravables"]
        ):
            advertencias.append("Hoja 2: la casilla 90 no es 84 menos 85 a 89.")
    if not (anio and periodo and nit and valores.get("ingresos_brutos")):
        advertencias.append("No se pudieron leer todos los datos de cabecera del formulario.")
    return {
        "formulario": "F-2593",
        "anio": int(anio) if anio.isdigit() else None,
        "periodo": int(periodo) if periodo.isdigit() else None,
        "numero_formulario": numero_formulario,
        "nit": nit,
        "razon_social": razon_social,
        "tarifa": tarifa,
        "recibo_490": recibo_490,
        "fecha_pago": fecha_490,
        "valores": valores,
        "filas_sin_nombre": sin_nombre,
        "ica": ica,
        "advertencias": advertencias,
    }


def _hoja_ica(p1: list[tuple[float, float, str]]) -> dict[str, str]:
    """Casillas 84-90 y 95-105 de la hoja 2 (columna derecha), por su fila en la rejilla de 12 pt."""
    salida: dict[str, str] = {}
    for x, y, texto in p1:
        if x < X_VALORES:
            continue
        numero = _numero(texto)
        if numero is None:
            continue
        for y0, mapa in ((ICA_BASE_Y, ICA_BASE), (ICA_PAGO_Y, ICA_PAGO)):
            fila = round((y0 - y) / PASO)
            if fila in mapa and abs((y0 - y) - fila * PASO) <= 2.5:
                salida[mapa[fila]] = _cadena(numero)
                break
    return salida


def _verificar(v: dict[str, str], tarifa: str) -> list[str]:
    """Comprobaciones aritmeticas del formulario: lo que no cuadra se avisa, no se corrige."""

    def d(k: str) -> Decimal:
        return Decimal(v.get(k, "0"))

    fallas = []
    if d("ingresos_brutos") - d("ingresos_no_constitutivos") != d("ingresos_netos"):
        fallas.append("Ingresos brutos menos no constitutivos no es igual a ingresos netos.")
    if d("anticipo_componente_nacional") + d("anticipo_componente_ica") != d("anticipo_simple"):
        fallas.append("Los componentes nacional e ICA no suman el anticipo SIMPLE.")
    if d("valor_a_pagar_ica") != d("anticipo_componente_ica"):
        fallas.append("El ICA a pagar no es igual al componente ICA del anticipo.")
    saldo_iva = (
        d("iva_generado")
        - d("iva_descontable")
        - d("saldo_favor_iva_anio_anterior")
        - d("excedente_iva_bimestre_anterior")
        - d("reteiva_practicada_a_la_empresa")
    )
    if saldo_iva != d("saldo_iva") - d("excedente_iva"):
        fallas.append(
            "La liquidacion del IVA no cuadra (generado, descontable, excedentes y retenciones)."
        )
    try:
        esperado = d("ingresos_netos") * Decimal(tarifa) / Decimal(100)
        if abs(esperado - d("anticipo_simple")) > Decimal("1000"):
            fallas.append("El anticipo SIMPLE no corresponde a ingresos netos por la tarifa.")
    except InvalidOperation:
        fallas.append("No se pudo leer la tarifa consolidada.")
    return fallas
