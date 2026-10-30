"""
Exporta la auditoria de cobros de un cliente a Excel: el soporte para una reclamacion formal.

Hojas: Resumen, Pagos (cada abono con sus facturas y su soporte), Facturas (lo facturado, lo pagado y
la diferencia con su posible explicacion) y Metodologia (como se armo, para que el cliente pueda
verificarlo).
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

PESOS = "#,##0.00;[Red]-#,##0.00"
FECHA = "dd/mm/yyyy"
_ENCABEZADO = PatternFill("solid", fgColor="1F3864")
_ALERTA = PatternFill("solid", fgColor="FCE4D6")
_AVISO = PatternFill("solid", fgColor="FFF2CC")


def _tabla(hoja, encabezados, filas, formatos=None, anchos=None):
    hoja.append(encabezados)
    for celda in hoja[hoja.max_row]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = _ENCABEZADO
        celda.alignment = Alignment(wrap_text=True, vertical="center")
    for fila in filas:
        hoja.append(fila)
    formatos = formatos or {}
    for col, formato in formatos.items():
        for (celda,) in hoja.iter_rows(min_row=2, min_col=col, max_col=col):
            celda.number_format = formato
    for i, ancho in enumerate(anchos or [], start=1):
        hoja.column_dimensions[get_column_letter(i)].width = ancho
    hoja.freeze_panes = "A2"
    hoja.auto_filter.ref = hoja.dimensions


_CON_DESCUENTO = ("Pagada con descuento sin explicar", "Pagada con retencion sin certificar")


def _sin_explicar(f: dict):
    """Lo que el cliente desconto al pagar y la retencion probable no explica (0 dentro del redondeo
    de +-2 pesos). Una factura sin pago o con pago parcial es deuda, no descuento: aqui va en 0."""
    if f["situacion"] not in _CON_DESCUENTO:
        return 0
    resto = f["diferencia"] - f["retencion_probable"]
    return resto if abs(resto) > 2 else 0


def _explicacion(f: dict) -> str:
    if f["explicacion"]:
        return f["explicacion"]
    if f["situacion"] == "Pagada con descuento sin explicar":
        return "Ninguna retencion estandar da esa diferencia"
    return "-"


def exportar_xlsx(informe: dict, empresa_nombre: str = "") -> bytes:
    cliente = informe["cliente"]
    r = informe["resumen"]
    libro = Workbook()

    # ---------------------------------------------------------------- Resumen
    hoja = libro.active
    hoja.title = "Resumen"
    hoja.append([f"Auditoria de cobros - {cliente['nombre']}"])
    hoja["A1"].font = Font(bold=True, size=14)
    periodo = "todo el historial"
    if informe.get("desde") or informe.get("hasta"):
        periodo = f"{informe.get('desde') or 'inicio'} a {informe.get('hasta') or 'hoy'}"
    for etiqueta, valor in (
        ("Emisor", empresa_nombre),
        ("Cliente", cliente["nombre"]),
        ("NIT del cliente", cliente["documento"]),
        ("Plazo de pago pactado (dias)", cliente["dias_credito"]),
        ("Periodo", periodo),
        ("Generado", informe["generado"].strftime("%d/%m/%Y %H:%M")),
    ):
        hoja.append([etiqueta, valor])
    hoja.append([])
    filas = (
        ("Facturas de venta validas", r["facturas_emitidas"], None),
        ("Total facturado", r["facturado"], PESOS),
        ("Notas credito que reducen facturas cobrables", r["notas_credito"], PESOS),
        ("Facturas anuladas (fuera del calculo)", r["anuladas"], None),
        ("  notas credito que las anularon", r["notas_credito_de_anuladas"], PESOS),
        ("Retenciones registradas con certificado", r["retenciones_registradas"], PESOS),
        ("Valor esperado a recibir", r["esperado"], PESOS),
        ("Pagos recibidos (extracto bancario)", r["pagos"], None),
        ("Total recibido", r["cobrado"], PESOS),
        ("  de ellos ya registrados en el ERP", r["cobrado_confirmado"], PESOS),
        ("Pagos que no se pudieron asociar a una factura", r["pagos_sin_asociar"], None),
        ("Valor recibido sin factura asociada", r["valor_sin_asociar"], PESOS),
        (
            "Descontado que cuadra con retenciones estandar (pedir certificados)",
            r["descontado_retenciones_probables"],
            PESOS,
        ),
        ("  facturas afectadas", r["facturas_con_retencion_probable"], None),
        ("  tarifa habitual detectada", r["retencion_habitual"] or "-", None),
        ("Descontado SIN explicacion (reclamar)", r["descontado_sin_explicar"], PESOS),
        ("  facturas afectadas", r["facturas_con_descuento_sin_explicar"], None),
        ("Facturas con pago parcial", r["facturas_pago_parcial"], None),
        ("  saldo por cobrar de esas facturas (reclamar)", r["saldo_pago_parcial"], PESOS),
        ("Facturas sin ningun pago", r["facturas_sin_pago"], None),
        ("  valor de esas facturas", r["saldo_sin_pago"], PESOS),
        ("Saldo pendiente total", r["saldo_pendiente"], PESOS),
    )
    for etiqueta, valor, formato in filas:
        hoja.append([etiqueta, valor])
        if formato:
            hoja.cell(row=hoja.max_row, column=2).number_format = formato
        if "reclamar" in etiqueta or "Saldo pendiente" in etiqueta:
            for celda in hoja[hoja.max_row]:
                celda.font = Font(bold=True)
                celda.fill = _ALERTA
    hoja.column_dimensions["A"].width = 62
    hoja.column_dimensions["B"].width = 26

    # ---------------------------------------------------------------- Pagos
    hoja = libro.create_sheet("Pagos")
    filas = []
    for p in informe["pagos"]:
        s = p["soporte"] or {}
        facturas = "; ".join(f"{f['numero']} ({f['valor']:,.2f})" for f in p["facturas"])
        filas.append(
            [
                p["fecha"],
                p["valor"],
                p["banco"],
                p["cuenta"],
                p["descripcion"],
                facturas or "-",
                p["sin_asociar"],
                {
                    "CONFIRMADA": "Registrada",
                    "PROPUESTA": "Propuesta",
                    "SIN_ASOCIAR": "Sin asociar",
                }[p["estado"]],
                p["razon"],
                s.get("archivo") or ("cuerpo del correo" if s else "-"),
                s.get("remitente", ""),
                s.get("recibido").strftime("%d/%m/%Y") if s.get("recibido") else "",
                s.get("pagador", ""),
                s.get("documento_pagador", ""),
                s.get("referencia", ""),
                s.get("cuenta_origen", ""),
                s.get("facturas_citadas", ""),
            ]
        )
    _tabla(
        hoja,
        [
            "Fecha del pago",
            "Valor recibido",
            "Banco",
            "Cuenta destino",
            "Descripcion en el extracto",
            "Facturas asociadas (valor aplicado)",
            "Valor sin asociar",
            "Asociacion",
            "Criterio de la asociacion",
            "Soporte (archivo)",
            "Remitente del soporte",
            "Soporte recibido",
            "Pagador segun soporte",
            "NIT del pagador",
            "Referencia",
            "Cuenta origen",
            "Facturas citadas en el soporte",
        ],
        filas,
        formatos={1: FECHA, 2: PESOS, 7: PESOS},
        anchos=[12, 15, 13, 14, 32, 40, 13, 12, 40, 30, 30, 12, 28, 14, 14, 14, 20],
    )
    for fila in hoja.iter_rows(min_row=2):
        if fila[7].value == "Sin asociar":
            for celda in fila:
                celda.fill = _ALERTA

    # ---------------------------------------------------------------- Facturas
    hoja = libro.create_sheet("Facturas")
    filas = []
    for f in informe["facturas"]:
        pagos = "; ".join(
            f"{p['fecha']:%d/%m/%Y} {p['valor']:,.2f}{'' if p['estado'] == 'CONFIRMADA' else ' (prop.)'}"
            for p in f["pagos"]
        )
        filas.append(
            [
                f["numero"],
                f["tipo"],
                f["estado"],
                f["fecha"],
                f["vence"],
                f["subtotal"],
                f["iva"],
                f["total"],
                f["nota_credito"],
                f["nota_credito_numero"],
                f["retenciones_registradas"],
                f["esperado"],
                f["pagado_confirmado"] + f["pagado_propuesto"],
                f["diferencia"],
                f["situacion"],
                _explicacion(f),
                f["retencion_probable"],
                _sin_explicar(f),
                f["dias_vencida"],
                pagos,
            ]
        )
    _tabla(
        hoja,
        [
            "Factura",
            "Tipo",
            "Estado DIAN",
            "Emision",
            "Vence",
            "Base (subtotal)",
            "IVA",
            "Total",
            "Nota credito",
            "No. nota credito",
            "Retenciones registradas",
            "Esperado a recibir",
            "Pagado",
            "Diferencia",
            "Situacion",
            "Explicacion de la diferencia",
            "Retencion probable",
            "Descuento sin explicar",
            "Dias vencida",
            "Pagos (fecha valor)",
        ],
        filas,
        formatos={
            4: FECHA,
            5: FECHA,
            **{c: PESOS for c in (6, 7, 8, 9, 11, 12, 13, 14, 17, 18)},
        },
        anchos=[10, 6, 11, 11, 11, 15, 13, 15, 13, 11, 13, 15, 15, 14, 30, 38, 14, 14, 9, 40],
    )
    for fila in hoja.iter_rows(min_row=2):
        situacion = fila[14].value or ""
        if "sin explicar" in situacion or situacion in ("Sin pago", "Pago parcial"):
            for celda in fila:
                celda.fill = _ALERTA
        elif "retencion" in situacion:
            for celda in fila:
                celda.fill = _AVISO

    # ---------------------------------------------------------------- Metodologia
    hoja = libro.create_sheet("Metodologia")
    for linea in (
        "Como se armo esta auditoria",
        "",
        "1. Facturas: las facturas electronicas de venta emitidas al NIT del cliente, tal como las valido la DIAN. "
        "Las anuladas y las notas credito no se cobran; una nota credito vinculada a una factura reduce su valor.",
        "2. Pagos: los abonos del extracto bancario identificados como del cliente (por su NIT o su nombre en la "
        "descripcion del banco) y el soporte de pago recibido por correo con el mismo valor y fecha cercana.",
        "3. Asociacion pago-factura: 'Registrada' es la que ya esta registrada en el ERP. 'Propuesta' se calcula en "
        "este orden: facturas citadas en el soporte; una factura con exactamente ese valor; varias facturas que "
        "suman exactamente el pago; facturas cuya diferencia con el pago corresponde a una retencion estandar; la "
        "factura mas antigua con un saldo algo mayor.",
        "4. Diferencia = esperado a recibir - pagado. Se compara contra las combinaciones de retencion en la fuente "
        "(0 a 11 %), reteICA (0 a 13,8 por mil) y reteIVA (15 % del IVA). Si una combinacion da exactamente la "
        "diferencia (+-2 pesos), se marca como 'retencion sin certificar': corresponde pedir el certificado de "
        "retencion. Si ninguna cuadra, queda como 'descuento sin explicar': corresponde reclamar el valor.",
        "5. Las asociaciones propuestas no modifican la contabilidad ni la cartera hasta que se confirman en el ERP.",
    ):
        hoja.append([linea])
        hoja.cell(row=hoja.max_row, column=1).alignment = Alignment(wrap_text=True)
    hoja["A1"].font = Font(bold=True, size=13)
    hoja.column_dimensions["A"].width = 130

    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
