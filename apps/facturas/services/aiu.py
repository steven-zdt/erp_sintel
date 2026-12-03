"""
Factura normal o con AIU (Administracion, Imprevistos y Utilidad).

En una factura con AIU (contratos de obra, vigilancia, aseo...) el IVA no va sobre el subtotal sino solo sobre la
utilidad: FST355 tiene subtotal 3.819.484 (con A 4 %, I 2 %, U 5 % = 190.974,20) e IVA 19 % = 36.285,10. El IVA de la
factura es el del documento fiscal y no se recalcula; aqui solo se deduce la base gravable real (IVA / tarifa) para
distinguirla de una factura normal (base gravable = subtotal).

Gotcha conocido (FV318, decision del usuario 2026-11-03): AIU detecta bien la base gravable usando
Factura.subtotal/impuestos de cabecera, pero el sistema NO modela ningun descuento de cabecera -- no
existe un campo `descuento` en `Factura` ni en `ItemFactura`, y el parser UBL
(`services/document_parser/xml_parser/parser.py`) nunca extrae `AllowanceCharge`: el `subtotal` que se
guarda es `LineExtensionAmount` y el `total` es `PayableAmount` del XML, tal cual, sin descomponer
ningun descuento. FV318 es AIU Y tiene un descuento de cabecera (item.subtotal=1.679.522, pero el
contrato real, ya con el descuento aplicado, es subtotal=241.851,17; el IVA del 19 % va sobre
$12.092,58 = 5 % de ese subtotal YA con descuento). Como el parser nunca separo ese descuento,
`Factura.subtotal` quedo con el valor correcto (post-descuento, tal como vino en `LineExtensionAmount`
del XML real), pero `ItemFactura` conserva el valor de linea pre-descuento (1.679.522) porque esa es
la cantidad que trae la linea del XML -- de ahi que una vista que sume items en vez de usar la
cabecera de la Factura (como hacia `Venta` antes de `VentaCRUDService.vincular_factura()`, o como
haria cualquier reporte nuevo que no se apoye en `Factura.subtotal/impuestos/total`) calcule mal.
Mientras no exista un campo real de descuento, **cualquier calculo de totales de una Factura debe
usar `Factura.subtotal/impuestos/total` de cabecera, nunca sumar `ItemFactura`** -- es la unica
fuente ya neta de descuento. Si en el futuro aparecen mas facturas con este patron, el trabajo
pendiente es extraer `AllowanceCharge` del XML y modelarlo (campo `descuento` en `Factura` y/o
`ItemFactura`) en vez de seguir confiando en que el subtotal de cabecera ya viene neto.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

TARIFA_GENERAL = Decimal("19")
# Por debajo de esto la base gravable ya no es el subtotal (redondeos y lineas exentas sueltas quedan por encima).
UMBRAL_AIU = Decimal("0.90")


def analisis_iva(factura) -> dict[str, Any]:
    """{es_aiu, tarifa, base_gravable, porcentaje_gravado} de una factura (sin consultar su XML)."""
    tarifas_todas = list(factura.items.values_list("porcentaje_iva", flat=True))
    tarifas_no_cero = [t for t in tarifas_todas if t and t > 0]
    tarifa = max(tarifas_no_cero) if tarifas_no_cero else TARIFA_GENERAL
    # Decimal(str(...)): recien creada por la carga, la instancia aun trae los montos del DTO como texto
    subtotal = Decimal(str(factura.subtotal or 0))
    impuestos = Decimal(str(factura.impuestos or 0))
    if impuestos <= 0 or subtotal <= 0:
        return {"es_aiu": False, "tarifa": None, "base_gravable": None, "porcentaje_gravado": None}
    base = (impuestos * 100 / tarifa).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    proporcion = base / subtotal
    return {
        # Varias tarifas -- INCLUIDO el 0 % de lineas excluidas/exentas -- tambien bajan la
        # proporcion: solo es AIU si TODAS las lineas comparten una unica tarifa, y esa tarifa no
        # es cero. Hallazgo real 2026-11-03 (PLAN_ACCION_AUDITORIA_FACTURAS.md, usando las
        # facturas AIU ya procesadas como ejemplo): antes de contar el 0 % aqui, 18 de 24 facturas
        # reales marcadas AIU eran facturas normales con una linea excluida/exenta mezclada
        # (telefonia, suscripciones de software, mercado) -- ver memoria.md 2026-11-03.
        "es_aiu": proporcion < UMBRAL_AIU and len(set(tarifas_todas)) == 1,
        "tarifa": tarifa,
        "base_gravable": base,
        "porcentaje_gravado": (proporcion * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
    }


# ── Modalidad del IVA con evidencia del documento (decision del usuario 2026-11-18) ──────────────
# La factura AIU se decide al facturar: el ERP la distingue con lo que trae el XML, no con supuestos.
# - Nota: la DIAN pide en la factura AIU la nota «Contrato de servicios AIU por concepto de: ...».
# - Base gravable: el IVA de la linea va sobre una base (TaxableAmount) menor que el valor de la linea.
# Las dos -> AIU. Solo una (o, sin XML, solo la proporcion IVA/subtotal) -> REVISAR (sin certeza no se
# asume; los montos del XML no cambian y la factura se contabiliza igual, decision del usuario).

MODALIDAD_NORMAL = "NORMAL"
MODALIDAD_AIU = "AIU"
MODALIDAD_REVISAR = "REVISAR"

_PALABRA_AIU = re.compile(r"(?<![A-Za-z0-9])AIU(?![A-Za-z0-9])")


def _dec(valor) -> Decimal | None:
    try:
        return Decimal(str(valor).strip())
    except Exception:
        return None


# Esquemas de impuesto de la DIAN (tabla 13.2.6.1 del anexo tecnico): 01 IVA, 04 INC, 22 bolsas, ...
ESQUEMA_IVA = "01"


def impuestos_por_esquema(ubl_xml: str | bytes | None) -> dict[str, Decimal] | None:
    """{esquema: valor} del TaxTotal de CABECERA del documento (no de las lineas). None si no hay XML legible.

    La cabecera de la factura (`Factura.impuestos`) suma todos los esquemas; el IVA es solo el 01.
    """
    if not ubl_xml:
        return None
    from services.document_parser.xml_parser.core import first, parse_xml_bytes, text, xpath
    from services.document_parser.xml_parser.parser import documento_ubl

    try:
        datos = ubl_xml.encode("utf-8") if isinstance(ubl_xml, str) else ubl_xml
        raiz, tipo = documento_ubl(parse_xml_bytes(datos))
    except Exception:
        return None
    if tipo not in ("Invoice", "CreditNote", "DebitNote"):
        return None
    totales: dict[str, Decimal] = {}
    for tt in xpath(raiz, "./*[local-name()='TaxTotal']"):
        for ts in xpath(tt, "./*[local-name()='TaxSubtotal']"):
            esquema = text(
                first(
                    ts,
                    ".//*[local-name()='TaxCategory']//*[local-name()='TaxScheme']//*[local-name()='ID']",
                )
            )
            monto = _dec(text(first(ts, "./*[local-name()='TaxAmount']")))
            if esquema and monto is not None:
                totales[esquema] = totales.get(esquema, Decimal("0")) + monto
    return {k: v.quantize(Decimal("0.01")) for k, v in totales.items()}


def evidencia_xml(ubl_xml: str | bytes | None) -> dict[str, Any] | None:
    """Lo que el XML dice del AIU: {nota_aiu, texto_nota, base_gravable_reducida, base_gravable_iva,
    valor_lineas_gravadas}. None si no hay XML legible (p. ej. una factura del listado DIAN)."""
    if not ubl_xml:
        return None
    from services.document_parser.xml_parser.core import first, parse_xml_bytes, text, xpath
    from services.document_parser.xml_parser.parser import documento_ubl

    try:
        datos = ubl_xml.encode("utf-8") if isinstance(ubl_xml, str) else ubl_xml
        raiz, tipo = documento_ubl(parse_xml_bytes(datos))
    except Exception:
        return None
    if tipo not in ("Invoice", "CreditNote", "DebitNote"):
        return None

    # Notas de cabecera y de linea (solo cbc:Note: la firma base64 nunca cuenta)
    texto_nota = ""
    for nota in xpath(raiz, ".//*[local-name()='Note']"):
        contenido = (nota.text or "").strip()
        if _PALABRA_AIU.search(contenido):
            texto_nota = contenido[:300]
            break

    base_iva = Decimal("0")
    valor_gravado = Decimal("0")
    valor_total = Decimal("0")
    reducida = False
    lineas = xpath(
        raiz,
        ".//*[local-name()='InvoiceLine' or local-name()='CreditNoteLine' or local-name()='DebitNoteLine']",
    )
    for linea in lineas:
        valor_linea = _dec(text(first(linea, "./*[local-name()='LineExtensionAmount']")))
        valor_total += valor_linea or Decimal("0")
        # Cargos de la linea (ChargeIndicator=true) van dentro del valor de la linea pero no son base
        # del IVA (p. ej. compras de supermercado: 23.465,58 - cargo 3.916 = base 19.549,58): no son AIU.
        if valor_linea:
            for cargo in xpath(linea, "./*[local-name()='AllowanceCharge']"):
                es_cargo = (text(first(cargo, "./*[local-name()='ChargeIndicator']")) or "").lower()
                monto = _dec(text(first(cargo, "./*[local-name()='Amount']")))
                if es_cargo == "true" and monto:
                    valor_linea -= monto
        for ts in xpath(linea, ".//*[local-name()='TaxTotal']//*[local-name()='TaxSubtotal']"):
            categoria = first(ts, ".//*[local-name()='TaxCategory']")
            esquema = text(first(categoria, ".//*[local-name()='TaxScheme']//*[local-name()='ID']"))
            tarifa = _dec(text(first(categoria, "./*[local-name()='Percent']")))
            if esquema != "01" or not tarifa or tarifa <= 0:
                continue
            base = _dec(text(first(ts, "./*[local-name()='TaxableAmount']")))
            if base is None or not valor_linea:
                continue
            base_iva += base
            valor_gravado += valor_linea
            if base < valor_linea * UMBRAL_AIU:
                reducida = True
    return {
        "nota_aiu": bool(texto_nota),
        "texto_nota": texto_nota,
        "base_gravable_reducida": reducida,
        "base_gravable_iva": base_iva.quantize(Decimal("0.01")) if valor_gravado else None,
        "valor_lineas_gravadas": valor_gravado.quantize(Decimal("0.01")) if valor_gravado else None,
        # Valor de TODAS las lineas (con y sin IVA): en un AIU con Administracion e Imprevistos sin IVA, la utilidad
        # puede ser la unica linea gravada y la base solo se ve reducida frente al contrato completo.
        "valor_lineas_total": valor_total.quantize(Decimal("0.01")) if valor_total else None,
    }


def detectar_modalidad_iva(factura, ubl_xml: str | None = None) -> dict[str, Any]:
    """{modalidad, base_gravable, motivo, evidencias} de una factura con lo que trae su documento."""
    if ubl_xml is None:
        anexos = getattr(factura, "anexos", None) if _tiene_anexos(factura) else None
        ubl_xml = getattr(anexos, "ubl_xml", None) if anexos else None
    evidencia = evidencia_xml(ubl_xml)
    numerico = analisis_iva(factura)
    base_numerica = numerico.get("base_gravable")
    resultado: dict[str, Any] = {
        "evidencias": {
            "xml": {
                k: (str(v) if isinstance(v, Decimal) else v) for k, v in (evidencia or {}).items()
            }
            or None,
            "proporcion_iva_subtotal": str(numerico["porcentaje_gravado"])
            if numerico.get("porcentaje_gravado") is not None
            else None,
        }
    }
    if evidencia is not None:
        nota, reducida = evidencia["nota_aiu"], evidencia["base_gravable_reducida"]
        base = evidencia["base_gravable_iva"]
        total_lineas = evidencia.get("valor_lineas_total")
        if (
            nota
            and not reducida
            and base is not None
            and total_lineas
            and base < total_lineas * UMBRAL_AIU
        ):
            reducida = True  # con la nota AIU, la base frente al contrato completo tambien prueba la utilidad
        if nota and reducida:
            return {
                **resultado,
                "modalidad": MODALIDAD_AIU,
                "base_gravable": base,
                "motivo": "El XML trae la nota «Contrato de servicios AIU» y el IVA va sobre una base "
                "gravable menor que el valor facturado (IVA solo sobre la utilidad).",
            }
        if nota:
            return {
                **resultado,
                "modalidad": MODALIDAD_REVISAR,
                "base_gravable": base,
                "motivo": "El XML dice «AIU» pero el IVA va sobre todo el subtotal: confirmar si es AIU.",
            }
        if reducida:
            return {
                **resultado,
                "modalidad": MODALIDAD_REVISAR,
                "base_gravable": base,
                "motivo": "El IVA va sobre una base gravable menor que el valor facturado pero el XML "
                "no trae la nota AIU: puede ser AIU o un descuento.",
            }
        return {**resultado, "modalidad": MODALIDAD_NORMAL, "base_gravable": None, "motivo": ""}
    if numerico["es_aiu"]:
        return {
            **resultado,
            "modalidad": MODALIDAD_REVISAR,
            "base_gravable": base_numerica,
            "motivo": "Sin XML: el IVA es mucho menor que el 19 % del subtotal (posible AIU); "
            "confirmar con el documento.",
        }
    return {**resultado, "modalidad": MODALIDAD_NORMAL, "base_gravable": None, "motivo": ""}


def _tiene_anexos(factura) -> bool:
    try:
        return factura.anexos is not None
    except Exception:  # RelatedObjectDoesNotExist
        return False
