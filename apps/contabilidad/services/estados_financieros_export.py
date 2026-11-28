"""
Exportacion de los estados financieros NIIF a Excel y PDF.

No calcula nada: arma las tablas con lo que devuelven los servicios de `estados_financieros` (los mismos numeros de la
API y de la pantalla) y las dibuja en `.xlsx` (importes numericos, con formato) o en `.pdf` (importes ya formateados).
Paquete: Situacion Financiera al `corte`, Resultados, Cambios en el Patrimonio y Flujo de Efectivo del año de `corte` y las notas.
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.contabilidad.services import estados_financieros as ef

# Estilos de fila: ENCABEZADO (titulo de seccion), LINEA, SUBTOTAL, TOTAL.
ENCABEZADO, LINEA, SUBTOTAL, TOTAL = "ENCABEZADO", "LINEA", "SUBTOTAL", "TOTAL"
MONEDA, PORCENTAJE, TEXTO = "moneda", "porcentaje", "texto"


def _tabla(titulo, subtitulo, columnas, filas, pie=()):
    """columnas: [(titulo, tipo)]; filas: [(estilo, [celdas])] con una celda por columna."""
    return {
        "titulo": titulo,
        "subtitulo": subtitulo,
        "columnas": columnas,
        "filas": filas,
        "pie": [p for p in pie if p],
    }


def _fecha(valor: str | None) -> str:
    return date.fromisoformat(valor).strftime("%d/%m/%Y") if valor else ""


def _columnas_valor(comparativo: bool, base: str) -> list[tuple[str, str]]:
    columnas = [("Valor", MONEDA), (f"% {base}", PORCENTAJE)]
    if comparativo:
        columnas += [
            ("Año anterior", MONEDA),
            (f"% {base}", PORCENTAJE),
            ("Variación $", MONEDA),
            ("Variación %", PORCENTAJE),
        ]
    return columnas


def _celdas_linea(f: dict, comparativo: bool, clave_pct: str, clave_pct_prev: str) -> list:
    celdas = [f["valor"], f.get(clave_pct)]
    if comparativo:
        celdas += [
            f["valor_anterior"],
            f.get(clave_pct_prev),
            f["variacion_absoluta"],
            f["variacion_relativa"],
        ]
    return celdas


def _verificacion(v: dict, que: str) -> str:
    if v["cuadra"]:
        return f"Verificación: {que} cuadra."
    return f"ATENCIÓN: {que} no cuadra, diferencia {v['diferencia']}."


def _situacion(corte: date, comparativo: bool) -> dict:
    r = ef.situacion_financiera(corte, comparativo=comparativo)
    comp = bool(r["corte_comparativo"])
    columnas = [("Concepto", TEXTO), ("Nota", TEXTO), *_columnas_valor(comp, "del bloque")]
    sin_celdas = [None] * (len(columnas) - 1)
    filas = []
    tipos = {clave: tipo for clave, _e, tipo in ef.SECCIONES_ESF}
    total_de = {
        "ACTIVO": r["totales"]["total_activos"],
        "PASIVO": r["totales"]["total_pasivos"],
        "PATRIMONIO": r["totales"]["total_patrimonio"],
    }
    secciones = r["secciones"]
    for i, sec in enumerate(secciones):
        filas.append((ENCABEZADO, [sec["etiqueta"], *sin_celdas]))
        for f in sec["lineas"]:
            filas.append(
                (
                    LINEA,
                    [
                        f["etiqueta"],
                        f["nota"],
                        *_celdas_linea(f, comp, "porcentaje", "porcentaje_anterior"),
                    ],
                )
            )
        t = sec["total"]
        filas.append(
            (
                SUBTOTAL,
                [t["etiqueta"], None, *_celdas_linea(t, comp, "porcentaje", "porcentaje_anterior")],
            )
        )
        tipo = tipos[sec["clave"]]
        ultima_del_tipo = i + 1 == len(secciones) or tipos[secciones[i + 1]["clave"]] != tipo
        if ultima_del_tipo:
            g = total_de[tipo]
            filas.append(
                (
                    TOTAL,
                    [
                        g["etiqueta"],
                        None,
                        *_celdas_linea(g, comp, "porcentaje", "porcentaje_anterior"),
                    ],
                )
            )
    g = r["totales"]["total_pasivos_patrimonio"]
    filas.append(
        (TOTAL, [g["etiqueta"], None, *_celdas_linea(g, comp, "porcentaje", "porcentaje_anterior")])
    )
    periodo = f"Al {_fecha(r['corte'])}" + (f" y {_fecha(r['corte_comparativo'])}" if comp else "")
    return _tabla(
        "Estado de Situación Financiera",
        periodo,
        columnas,
        filas,
        [_verificacion(r["verificacion"], "Activos = Pasivos + Patrimonio"), *r["advertencias"]],
    )


def _resultados(inicio: date, corte: date, comparativo: bool) -> dict:
    r = ef.estado_resultados(inicio, corte, comparativo=comparativo)
    comp = bool(r["comparar_inicio"])
    columnas = [("Concepto", TEXTO), ("Nota", TEXTO), *_columnas_valor(comp, "ingresos")]
    filas = []
    for f in r["lineas"]:
        estilo = LINEA if f["tipo"] == "rubro" else TOTAL
        filas.append(
            (
                estilo,
                [
                    f["etiqueta"],
                    f["nota"],
                    *_celdas_linea(f, comp, "porcentaje_ingresos", "porcentaje_ingresos_anterior"),
                ],
            )
        )
    periodo = f"Del {_fecha(r['fecha_inicio'])} al {_fecha(r['fecha_fin'])}"
    if comp:
        periodo += f" y del {_fecha(r['comparar_inicio'])} al {_fecha(r['comparar_fin'])}"
    return _tabla("Estado de Resultados", periodo, columnas, filas, r["advertencias"])


def _flujo(inicio: date, corte: date, comparativo: bool) -> list[dict]:
    """El estado de flujos y, si hubo ajustes de apertura, su anexo de conciliacion."""
    r = ef.flujo_efectivo(inicio, corte, comparativo=comparativo)
    comp = bool(r["comparar_inicio"])
    columnas = [("Concepto", TEXTO), ("Valor", MONEDA)]
    if comp:
        columnas += [("Año anterior", MONEDA), ("Variación $", MONEDA), ("Variación %", PORCENTAJE)]

    def celdas(f):
        base = [f["etiqueta"], f["valor"]]
        if comp:
            base += [f["valor_anterior"], f["variacion_absoluta"], f["variacion_relativa"]]
        return base

    sin_celdas = [None] * (len(columnas) - 1)
    filas = []
    for act in r["actividades"]:
        filas.append((ENCABEZADO, [act["etiqueta"], *sin_celdas]))
        filas += [(LINEA, celdas(f)) for f in act["lineas"]]
        filas.append((SUBTOTAL, celdas(act["total"])))
    filas.append((TOTAL, celdas(r["resumen"]["flujo_neto"])))
    filas.append((LINEA, celdas(r["resumen"]["efectivo_inicial"])))
    filas.append((TOTAL, celdas(r["resumen"]["efectivo_final"])))
    periodo = f"Del {_fecha(r['fecha_inicio'])} al {_fecha(r['fecha_fin'])} · método indirecto"
    estado = _tabla(
        "Estado de Flujos de Efectivo",
        periodo,
        columnas,
        filas,
        [
            _verificacion(r["verificacion"], "El flujo neto contra el cambio real del efectivo"),
            *[
                f"Transacción sin efectivo (fuera del flujo): {t['etiqueta']}, {_moneda(t['valor'])}."
                for t in r["no_monetarias"]
            ],
            *r.get("advertencias", []),
        ],
    )
    return [estado, *_conciliacion(r)]


def _de_asiento(detalle: dict) -> str:
    """Renglon de detalle de un asiento: numero y descripcion, recortada."""
    descripcion = " ".join(detalle["descripcion"].split())
    if len(descripcion) > 110:
        descripcion = descripcion[:107].rstrip() + "..."
    return f"— {detalle['numero']}: {descripcion}"


def _conciliacion(r: dict) -> list[dict]:
    """Anexo del flujo: del balance al cierre anterior al saldo del que parte (solo si hubo ajustes de apertura)."""
    if not r["conciliacion_apertura"]:
        return []
    previo = date.fromisoformat(r["fecha_inicio"]) - timedelta(days=1)
    columnas = [
        ("Rubro", TEXTO),
        (f"Balance al {previo:%d/%m/%Y}", MONEDA),
        ("Ajustes de apertura", MONEDA),
        ("Saldo inicial del flujo", MONEDA),
        (f"Saldo al {_fecha(r['fecha_fin'])}", MONEDA),
        ("Variación en el flujo", MONEDA),
    ]
    claves = ("saldo_balance", "ajustes", "saldo_inicial", "saldo_final", "variacion")
    filas = []
    for f in r["conciliacion_apertura"]:
        filas.append((SUBTOTAL, [f["etiqueta"], *[f[c] for c in claves]]))
        filas += [
            (LINEA, [_de_asiento(a), None, a["valor"], None, None, None]) for a in f["asientos"]
        ]
    tabla = _tabla(
        "Conciliación del saldo inicial del flujo",
        "Anexo del Estado de Flujos de Efectivo",
        columnas,
        filas,
        [
            "El flujo parte del saldo inicial ya ajustado. Los ajustes de apertura no movieron efectivo en el periodo "
            "y requieren soporte."
        ],
    )
    return [{**tabla, "anexo": True}]


def _patrimonio(inicio: date, corte: date) -> dict:
    r = ef.cambios_patrimonio(inicio, corte)
    columnas = (
        [("Concepto", TEXTO)]
        + [(c["etiqueta"], MONEDA) for c in r["columnas"]]
        + [("Total", MONEDA)]
    )
    claves = [c["clave"] for c in r["columnas"]]
    filas = []
    for f in r["filas"]:
        estilo = (
            TOTAL
            if f["clave"] == "saldo_final"
            else SUBTOTAL
            if f["clave"] == "saldo_inicial"
            else LINEA
        )
        filas.append((estilo, [f["etiqueta"], *[f["valores"][c] for c in claves], f["total"]]))
        filas += [
            (LINEA, [_de_asiento(d), *[d["valores"][c] for c in claves], d["total"]])
            for d in f.get("detalle", [])
        ]
    periodo = f"Del {_fecha(r['fecha_inicio'])} al {_fecha(r['fecha_fin'])}"
    return _tabla(
        "Estado de Cambios en el Patrimonio",
        periodo,
        columnas,
        filas,
        [
            _verificacion(r["verificacion"], "El patrimonio final contra activos menos pasivos"),
            *r["advertencias"],
        ],
    )


def _notas(corte: date, comparativo: bool) -> list[dict]:
    r = ef.notas_estados_financieros(corte, comparativo=comparativo)
    comp = bool(r["corte_comparativo"])
    salida = []
    for n in r["notas"]:
        titulo = f"Nota {n['numero']}. {n['titulo']}"
        if n["tipo"] == "TEXTO":
            salida.append(_tabla(titulo, "", [("Texto", TEXTO)], [(LINEA, [n["texto"]])]))
            continue
        columnas = [("Cuenta", TEXTO), ("Descripción", TEXTO), ("Valor", MONEDA)]
        if comp:
            columnas.append(("Año anterior", MONEDA))

        def renglon(primera, segunda, f, comp=comp):
            return [primera, segunda, f["valor"]] + ([f["valor_anterior"]] if comp else [])

        filas = []
        for bloque in n.get("bloques") or [{"filas": n["filas"]}]:
            if "etiqueta" in bloque:
                filas.append(
                    (ENCABEZADO, [bloque["etiqueta"], None, None] + ([None] if comp else []))
                )
            filas += [(LINEA, renglon(f["codigo"], f["descripcion"], f)) for f in bloque["filas"]]
            if "total" in bloque:
                subtotal = renglon("", f"Subtotal {bloque['etiqueta'].lower()}", bloque["total"])
                filas.append((SUBTOTAL, subtotal))
        if n["total"]:
            filas.append((TOTAL, renglon("", "Total", n["total"])))
        if n.get("terceros"):
            filas.append(
                (ENCABEZADO, ["Cartera por tercero", None, None] + ([None] if comp else []))
            )
            for t in n["terceros"]:
                fila = [t["nit"], t["tercero"], t["valor"]]
                filas.append((LINEA, fila + ([None] if comp else [])))
        pie = []
        if n.get("detalle_presentado"):
            # Desglose de la nota presentada y firmada (el libro no lo tiene en ese detalle).
            filas.append(
                (
                    ENCABEZADO,
                    ["Detalle según la nota presentada", None, None] + ([None] if comp else []),
                )
            )
            for d in n["detalle_presentado"]:
                filas.append((LINEA, ["", d["descripcion"], d["valor"]] + ([None] if comp else [])))
            pie.append("Detalle tomado de las notas presentadas y firmadas del año.")
        salida.append(_tabla(titulo, "", columnas, filas, pie))
    if any(v == ef.PRESENTADO for v in (r.get("fuentes") or {}).values()):
        salida[-1]["pie"] = [
            *salida[-1].get("pie", []),
            "Las cifras de los años sin detalle en el libro (anteriores al corte de saldos iniciales) salen de los "
            "estados financieros presentados y firmados.",
        ]
    return salida


ROTULOS = (
    ("fecha_corte", "Fecha de corte"),
    ("fecha_generacion", "Fecha de generación"),
    ("estado_periodo", "Estado del periodo"),
    ("estado_aprobacion", "Estado de aprobación"),
    ("preparado_por", "Responsable de preparación"),
    ("responsable_certificacion", "Responsable de certificación"),
    ("naturaleza_cifras", "Naturaleza de las cifras"),
    ("moneda", "Moneda y unidad de presentación"),
    ("marco_tecnico", "Marco técnico contable"),
)


def _rotulos(informe: dict) -> dict:
    """Tabla de identificacion del informe y sus excepciones. `rotulo` la distingue de los estados."""
    definitivo = informe["definitivo"]
    filas = [(TOTAL, ["Estado del informe", "Definitivo" if definitivo else "Preliminar"])]
    filas += [(LINEA, [titulo, informe["rotulos"][clave]]) for clave, titulo in ROTULOS]
    for excepcion in informe["excepciones"]:
        nombre = "Excepción sin resolver" if excepcion["severidad"] == "critica" else "Advertencia"
        filas.append((LINEA, [nombre, excepcion["detalle"]]))
    pie = (
        []
        if definitivo
        else ["ATENCIÓN: este documento NO es un cierre definitivo y no debe certificarse."]
    )
    tabla = _tabla(
        informe["etiqueta"],
        informe["aviso"] or "",
        [("Dato", TEXTO), ("Valor", TEXTO)],
        filas,
        pie,
    )
    return {**tabla, "rotulo": True}


def construir(corte: date, *, comparativo: bool = True) -> dict:
    """Las tablas del paquete de estados financieros del año que termina en `corte`."""
    from apps.empresa.models import Empresa

    inicio = date(corte.year, 1, 1)
    empresa = Empresa.get_solo()
    tablas = [
        _situacion(corte, comparativo),
        _resultados(inicio, corte, comparativo),
        _patrimonio(inicio, corte),
        *_flujo(inicio, corte, comparativo),
        *_notas(corte, comparativo),
    ]
    informe = ef.naturaleza_informe(corte)
    # Los rotulos viajan DENTRO del documento: quien lo reciba debe ver si es preliminar, quien lo aprobo y que
    # excepciones tiene, sin depender de quien lo imprimio. Va como primera tabla para que sea lo primero que se lee.
    tablas.insert(0, _rotulos(informe))
    return {
        "empresa": empresa.razon_social if empresa else "",
        "nit": (f"{empresa.nit}-{empresa.dv}" if empresa.dv else empresa.nit) if empresa else "",
        "corte": corte,
        "informe": informe,
        "tablas": tablas,
    }


# --------------------------------------------------------------------------------------------------------------------
# Excel
# --------------------------------------------------------------------------------------------------------------------
FORMATO_XLSX = {MONEDA: "#,##0.00;[Red]-#,##0.00", PORCENTAJE: '0.00"%"'}
RELLENO = {
    ENCABEZADO: PatternFill("solid", fgColor="E7EEF8"),
    SUBTOTAL: PatternFill("solid", fgColor="F3F4F6"),
    TOTAL: PatternFill("solid", fgColor="DCE6F5"),
}


#  Excel rechaza estos caracteres en el nombre de una hoja; cualquier titulo de nota puede traerlos.
_PROHIBIDOS_HOJA = str.maketrans({c: " " for c in ":\\/?*[]"})


def _nombre_hoja(titulo: str, usadas: set[str]) -> str:
    limpio = " ".join(titulo.translate(_PROHIBIDOS_HOJA).split())
    base = limpio.replace("Estado de ", "").replace(".", "")[:28].strip() or "Hoja"
    nombre, i = base, 2
    while nombre in usadas:
        nombre, i = f"{base[:25]} {i}", i + 1
    usadas.add(nombre)
    return nombre


def a_xlsx(paquete: dict) -> bytes:
    libro = Workbook()
    libro.remove(libro.active)
    usadas: set[str] = set()
    for t in paquete["tablas"]:
        hoja = libro.create_sheet(_nombre_hoja(t["titulo"], usadas))
        hoja.append([paquete["empresa"]])
        hoja.append([f"NIT {paquete['nit']}"] if paquete["nit"] else [""])
        hoja.append([t["titulo"]])
        hoja.append([t["subtitulo"]])
        hoja.append([])
        for fila in range(1, 4):
            hoja.cell(fila, 1).font = Font(bold=True, size=13 if fila == 1 else 11)
        encabezado = len(t["columnas"])
        hoja.append([c[0] for c in t["columnas"]])
        for col in range(1, encabezado + 1):
            celda = hoja.cell(6, col)
            celda.font = Font(bold=True, color="FFFFFF")
            celda.fill = PatternFill("solid", fgColor="1F4E79")
            celda.alignment = Alignment(
                horizontal="left" if t["columnas"][col - 1][1] == TEXTO else "right"
            )
        for estilo, celdas in t["filas"]:
            hoja.append([float(v) if isinstance(v, Decimal) else v for v in celdas])
            numero = hoja.max_row
            for col, (_titulo, tipo) in enumerate(t["columnas"], start=1):
                celda = hoja.cell(numero, col)
                if tipo in FORMATO_XLSX and celda.value is not None:
                    celda.number_format = FORMATO_XLSX[tipo]
                if estilo != LINEA:
                    celda.font = Font(bold=True)
                    celda.fill = RELLENO[estilo]
                if tipo == TEXTO and len(t["columnas"]) == 1:
                    celda.alignment = Alignment(wrap_text=True, vertical="top")
        if t["pie"]:
            hoja.append([])
            for texto in t["pie"]:
                hoja.append([texto])
                hoja.cell(hoja.max_row, 1).font = Font(italic=True, color="555555")
        hoja.column_dimensions["A"].width = 100 if len(t["columnas"]) == 1 else 46
        for col in range(2, encabezado + 1):
            hoja.column_dimensions[get_column_letter(col)].width = 110 if t.get("rotulo") else 18
        hoja.freeze_panes = "A7"
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


# --------------------------------------------------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------------------------------------------------
def _moneda(v: Decimal | None) -> str:
    if v is None:
        return ""
    texto = f"{abs(v):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"-{texto}" if v < 0 else texto


def _porcentaje(v: Decimal | None) -> str:
    return (
        ""
        if v is None
        else f"{v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") + " %"
    )


def _celda_pdf(valor, tipo: str) -> str:
    if valor is None:
        return ""
    if tipo == MONEDA:
        return _moneda(valor)
    if tipo == PORCENTAJE:
        return _porcentaje(valor)
    return str(valor)


def a_pdf(paquete: dict) -> bytes:
    salida = io.BytesIO()
    doc = SimpleDocTemplate(
        salida,
        pagesize=landscape(A4),
        leftMargin=1.5 * cm,
        rightMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.5 * cm,
        title=f"Estados financieros {paquete['corte']:%d-%m-%Y}",
        author=paquete["empresa"],
    )
    estilos = getSampleStyleSheet()
    cuerpo = ParagraphStyle("cuerpo", parent=estilos["BodyText"], fontSize=8, leading=10)
    pie = ParagraphStyle(
        "pie", parent=cuerpo, textColor=colors.HexColor("#555555"), fontName="Helvetica-Oblique"
    )
    titulo = ParagraphStyle("titulo", parent=estilos["Heading2"], alignment=1, spaceAfter=2)
    centro = ParagraphStyle("centro", parent=cuerpo, alignment=1, fontSize=9)
    cabecera = ParagraphStyle("cabecera", parent=cuerpo, textColor=colors.white)

    elementos = []
    for i, t in enumerate(paquete["tablas"]):
        if i:
            elementos.append(PageBreak())
        elementos += [
            Paragraph(paquete["empresa"].upper(), titulo),
            Paragraph(f"NIT {paquete['nit']}" if paquete["nit"] else "", centro),
            Paragraph(f"<b>{t['titulo']}</b>", centro),
            Paragraph(t["subtitulo"], centro),
            Spacer(1, 0.3 * cm),
        ]
        columnas = t["columnas"]
        datos = [[Paragraph(f"<b>{c[0]}</b>", cabecera) for c in columnas]]
        for estilo, celdas in t["filas"]:
            negrita = estilo != LINEA
            datos.append(
                [
                    Paragraph(f"<b>{texto}</b>" if negrita and texto else texto, cuerpo)
                    if tipo == TEXTO
                    else _celda_pdf(v, tipo)
                    for v, (_t, tipo) in zip(celdas, columnas, strict=True)
                    for texto in [escape(_celda_pdf(v, tipo))]
                ]
            )
        ancho = landscape(A4)[0] - 3 * cm
        if len(columnas) == 1:
            anchos = [ancho]
        else:
            fijo = 2.9 * cm
            numericas = sum(1 for c in columnas if c[1] != TEXTO)
            textuales = len(columnas) - numericas
            anchos = [
                fijo if c[1] != TEXTO else (ancho - fijo * numericas) / textuales for c in columnas
            ]
        tabla = Table(datos, colWidths=anchos, repeatRows=1)
        estilo_tabla = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E79")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#D0D5DD")),
        ]
        for col, (_nombre, tipo) in enumerate(columnas):
            if tipo != TEXTO:
                estilo_tabla.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
        for n, (estilo, _c) in enumerate(t["filas"], start=1):
            if estilo == LINEA:
                continue
            fondo = {"ENCABEZADO": "#E7EEF8", "SUBTOTAL": "#F3F4F6", "TOTAL": "#DCE6F5"}[estilo]
            estilo_tabla += [
                ("BACKGROUND", (0, n), (-1, n), colors.HexColor(fondo)),
                ("FONTNAME", (0, n), (-1, n), "Helvetica-Bold"),
            ]
        tabla.setStyle(TableStyle(estilo_tabla))
        elementos.append(tabla)
        for texto in t["pie"]:
            elementos += [Spacer(1, 0.15 * cm), Paragraph(texto, pie)]
    doc.build(elementos)
    return salida.getvalue()


FORMATOS = {
    "xlsx": (a_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "pdf": (a_pdf, "application/pdf"),
}


def exportar(corte: date, formato: str, *, comparativo: bool = True) -> tuple[bytes, str, str]:
    """(contenido, tipo MIME, nombre de archivo) del paquete de estados financieros."""
    generar, mime = FORMATOS[formato]
    contenido = generar(construir(corte, comparativo=comparativo))
    return contenido, mime, f"Estados_financieros_{corte:%Y-%m-%d}.{formato}"
