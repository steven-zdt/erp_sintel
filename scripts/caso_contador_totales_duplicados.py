"""
Solo lectura. Arma el caso para el contador (hallazgo H9): facturas cuyo total persistido es distinto del XML,
con el asiento que quedo, el asiento correcto esperado y el asiento de ajuste PROPUESTO (borrador en papel: no se
registra nada). Escribe reportes/CASO_CONTADOR_TOTALES_DUPLICADOS.xlsx.
Uso: python scripts/djrun.py --revertir --settings=config.settings.prod scripts/caso_contador_totales_duplicados.py
"""

from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from apps.contabilidad.models import AsientoContable, PeriodoContable, Retencion
from apps.facturas.models import FacturaAnexos
from apps.proveedores.models import CuentasPagar, PagoProveedor
from services.document_parser.xml_parser.parser import parse_to_dto

D = Decimal
Q = D("0.01")
facturas, asientos, ajustes = [], [], []
for an in (
    FacturaAnexos.objects.exclude(ubl_xml="")
    .select_related("factura")
    .order_by("factura__fecha_emision")
):
    f = an.factura
    t = parse_to_dto(an.ubl_xml.encode(), "x.xml").get("totales") or {}
    tx, sx, ix = (D(str(t.get(k) or 0)) for k in ("total", "subtotal", "impuestos"))
    if abs(tx - f.total) <= D("0.01"):
        continue
    cxp = CuentasPagar.objects.filter(factura_uuid=f.uuid).first()
    pagos = PagoProveedor.objects.filter(cuenta_pagar=cxp).count() if cxp is not None else 0
    a = AsientoContable.objects.filter(
        documento_origen_app="facturas", documento_origen_modelo="Factura", documento_origen_id=f.id
    ).first()
    per = (
        PeriodoContable.objects.filter(fecha_inicio__lte=a.fecha, fecha_fin__gte=a.fecha).first()
        if a
        else None
    )
    rets = Retencion.objects.filter(
        documento_origen_app="facturas", documento_origen_modelo="Factura", documento_origen_id=f.id
    ).count()
    factor = (f.total / tx).quantize(D("0.0001")) if tx else None
    facturas.append(
        [
            f.numero,
            f.emisor_razon_social,
            f.emisor_nit,
            f.estado,
            f.fecha_emision.date(),
            f.subtotal,
            f.impuestos,
            f.total,
            sx,
            ix,
            tx,
            f.total - tx,
            factor,
            cxp.valor_total if cxp else None,
            cxp.estado_pago if cxp else "",
            pagos,
            rets,
            f.origen,
            f.source_system,
            f.created_at.date(),
            a.numero if a else "(sin asiento)",
            a.estado if a else "",
            a.fecha if a else None,
            per.periodo if per else "",
            per.estado if per else "",
        ]
    )
    if not a:
        continue
    for m in a.movimientos.select_related("cuenta").order_by("id"):
        cod = m.cuenta_codigo or (m.cuenta.codigo if m.cuenta_id else "")
        nom = m.cuenta.nombre if m.cuenta_id else ""
        cd, ch = (m.debe / 2).quantize(Q), (m.haber / 2).quantize(Q)
        asientos.append(
            [
                f.numero,
                a.numero,
                a.fecha,
                cod,
                nom,
                m.debe,
                m.haber,
                cd,
                ch,
                m.debe - cd,
                m.haber - ch,
            ]
        )
        # el ajuste invierte el exceso: lo que sobra en debe se acredita y viceversa
        ajustes.append([f.numero, a.numero, cod, nom, m.haber - ch, m.debe - cd])

porcuenta = {}
for r in asientos:
    acum = porcuenta.setdefault((r[3], r[4]), [D("0"), D("0")])
    acum[0] += r[9]
    acum[1] += r[10]

wb = Workbook()
ws = wb.active
ws.title = "Resumen"
tot_ex = sum(r[11] for r in facturas)
con_as = [r for r in facturas if r[20] != "(sin asiento)"]
filas = [
    ["CASO PARA EL CONTADOR - Facturas de compra con total distinto de su XML"],
    [],
    ["Facturas afectadas", len(facturas)],
    ["Con asiento aprobado (periodo cerrado)", len(con_as)],
    ["Exceso total en la cabecera de las facturas", tot_ex],
    ["Exceso total que llego a los asientos (debitos en exceso)", sum(r[9] for r in asientos)],
    [],
    ["Que paso"],
    [
        "Cada una de estas facturas quedo guardada con subtotal, IVA y total EXACTAMENTE el doble (factor 2.0000) de los "
        "del XML recibido y de la cuenta por pagar. Se cargaron entre el 26 y el 28/oct/2026 con origen DESCONOCIDO. El "
        "parser actual lee bien esos mismos XML y las cargas posteriores cuadran. CAUSA IDENTIFICADA: 18 de las 19 "
        "facturas traen un descuento a nivel de linea (AllowanceCharge del 50 %: Price 71.450, descuento 35.725, "
        "LineExtension 35.725). La carga de esos dias tomo el precio lleno x cantidad (sin descontar) y de ahi salieron "
        "subtotal, IVA y total al doble; la otra es la nota credito NC21076, que copia las lineas de la factura 1332978."
    ],
    [],
    ["Efecto contable"],
    [
        "Los asientos APROBADOS contabilizaron gasto, IVA descontable y pasivo (proveedores) por el doble. La hoja "
        "Asientos compara linea por linea lo registrado contra lo que corresponde (la mitad)."
    ],
    ["Exceso por cuenta (suma de los asientos aprobados)"],
    *[
        [
            f"{cod} {nom or ''}".strip(),
            f"debito en exceso {v[0]:,.2f} / credito en exceso {v[1]:,.2f}",
        ]
        for (cod, nom), v in sorted(porcuenta.items())
    ],
    [
        "IMPORTANTE: las 19 cuentas por pagar estan PAGADAS por su valor correcto (el del XML); los pagos debitaron "
        "proveedores por lo correcto, pero la factura acredito el doble. Por eso la cuenta de proveedores (233595) "
        "mantiene un saldo acreedor de mas igual al exceso, y gasto/IVA descontable estan inflados."
    ],
    [],
    ["Propuesta (para su decision)"],
    [
        "A (recomendada): asiento de AJUSTE por el exceso en un periodo ABIERTO (no se reabren periodos cerrados): hoja "
        "Ajuste propuesto, un juego de lineas por factura, referenciando el asiento original. Ademas, corregir la "
        "cabecera de la factura (subtotal/IVA/total) con un script auditado que deje copia del valor anterior."
    ],
    [
        "B: reabrir los periodos afectados, corregir los asientos originales y recerrar (mas invasivo; altera periodos "
        "ya cerrados)."
    ],
    [],
    ["Preguntas para el contador"],
    [
        "1. Algun periodo afectado ya se presento (IVA bimestral, retenciones, renta)? Si es asi hay que corregir declaraciones."
    ],
    ["2. Autoriza la opcion A (ajuste en periodo abierto) o prefiere B?"],
    [
        "3. La factura anulada y la nota credito NC21076 (sin asiento) tambien se corrigen en cabecera?"
    ],
    [
        "4. Hay retenciones o ICA calculados sobre estos valores? (columna retenciones de la hoja Facturas)."
    ],
    [
        "5. Confirmar contra extractos que los pagos a proveedor ya registrados (columna pagos) fueron por el valor correcto de la CxP."
    ],
]
for r in filas:
    ws.append(r)
ws["A1"].font = Font(bold=True, size=14)
for c in ("A8", "A11", "A14", "A18"):
    ws[c].font = Font(bold=True)
ws.column_dimensions["A"].width = 120
for row in ws.iter_rows():
    for c in row:
        c.alignment = Alignment(wrap_text=True, vertical="top")


def hoja(nombre, cabecera, datos, anchos=None):
    h = wb.create_sheet(nombre)
    h.append(cabecera)
    for c in h[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="305496")
    for r in datos:
        h.append(r)
    for i in range(1, len(cabecera) + 1):
        h.column_dimensions[get_column_letter(i)].width = (anchos or {}).get(i, 16)
    h.freeze_panes = "A2"
    return h


hoja(
    "Facturas",
    [
        "numero",
        "emisor",
        "nit",
        "estado",
        "fecha_emision",
        "subtotal_actual",
        "iva_actual",
        "total_actual",
        "subtotal_xml",
        "iva_xml",
        "total_xml",
        "exceso",
        "factor",
        "cxp_valor",
        "cxp_estado",
        "pagos",
        "retenciones",
        "origen",
        "source_system",
        "cargada",
        "asiento",
        "estado_asiento",
        "fecha_asiento",
        "periodo",
        "estado_periodo",
    ],
    facturas,
    {2: 34},
)
hoja(
    "Asientos",
    [
        "factura",
        "asiento",
        "fecha",
        "cuenta",
        "nombre",
        "debe_registrado",
        "haber_registrado",
        "debe_correcto",
        "haber_correcto",
        "debe_exceso",
        "haber_exceso",
    ],
    asientos,
    {5: 34},
)
aj = hoja(
    "Ajuste propuesto",
    ["factura", "asiento_original", "cuenta", "nombre", "DEBE_ajuste", "HABER_ajuste"],
    [r for r in ajustes if r[4] or r[5]],
    {4: 34},
)
dif = sum(r[4] for r in ajustes) - sum(r[5] for r in ajustes)
aj.append([])
aj.append(["TOTALES", "", "", "", sum(r[4] for r in ajustes), sum(r[5] for r in ajustes)])
aj.append(["Cuadre del ajuste (debe - haber)", "", "", "", dif])
wb.save("reportes/CASO_CONTADOR_TOTALES_DUPLICADOS.xlsx")
print(
    "facturas",
    len(facturas),
    "lineas asiento",
    len(asientos),
    "exceso",
    tot_ex,
    "cuadre ajuste",
    dif,
)
