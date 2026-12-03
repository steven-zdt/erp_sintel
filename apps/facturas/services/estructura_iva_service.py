"""
Analisis detallado de la ESTRUCTURA del IVA de una factura (decision del usuario 2026-12-03).

El sistema debe identificar siempre el tipo de IVA de cada factura y nunca asumir que todas son iguales. Este servicio
lee el XML UBL linea por linea (descripcion, cantidad, valor, tarifa, base gravable, cargos) y los totales de cabecera,
y devuelve:

- el TIPO de estructura: NORMAL_19, NORMAL_5, NORMAL_MIXTA (lineas gravadas y sin IVA), SIN_IVA, TARIFA_ATIPICA,
  AIU_IVA_SOBRE_UTILIDAD (nota AIU y base gravable reducida), AIU_IVA_PLENO (nota AIU pero el IVA se cobro sobre todo
  el valor), AIU_POR_DESGLOSE (lineas Administracion/Imprevistos/Utilidad sin nota) o REVISAR_BASE_REDUCIDA (base
  reducida sin nota AIU) y SIN_XML (no se infiere nada);
- el desglose por tarifa (base, IVA, lineas) y el de los otros impuestos del XML (INC, bolsas), que no son IVA;
- en un AIU: valor del contrato, base gravable (la utilidad), parte no gravada (A + I) y, si las lineas traen
  Administracion / Imprevistos / Utilidad por separado, sus valores y porcentajes sobre el costo directo;
- las ALERTAS: diferencias entre lineas y cabecera, IVA que no cuadra con base x tarifa, modalidad guardada que
  contradice el XML.

Solo lee: no modifica la factura ni sus montos. La modalidad (NORMAL/AIU/REVISAR) la sigue decidiendo
`ModalidadIvaService`; este analisis es la evidencia detallada que la respalda.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from apps.facturas.services.aiu import ESQUEMA_IVA, UMBRAL_AIU

CERO = Decimal("0")
TOLERANCIA = Decimal("1.00")
_PALABRA_AIU = re.compile(r"(?<![A-Za-z0-9])AIU(?![A-Za-z0-9])", re.IGNORECASE)
# Una linea es un componente AIU solo si su descripcion ES ese concepto (no si lo menciona de pasada).
_COMPONENTE = re.compile(
    r"^\s*(?:a\.?\s*i\.?\s*u\.?\s*[:\-–]?\s*)?(administraci[oó]n|imprevistos?|utilidad(?:es)?)\b",
    re.IGNORECASE,
)
ESQUEMAS_NO_IVA = {"04": "INC", "22": "BOLSAS", "ZZ": "OTRO"}

TIPOS = (
    "NORMAL_19",
    "NORMAL_5",
    "NORMAL_MIXTA",
    "SIN_IVA",
    "TARIFA_ATIPICA",
    "AIU_IVA_SOBRE_UTILIDAD",
    "AIU_IVA_PLENO",
    "AIU_POR_DESGLOSE",
    "REVISAR_BASE_REDUCIDA",
    "SIN_XML",
)


def _d(valor) -> Decimal | None:
    try:
        return Decimal(str(valor).strip())
    except Exception:
        return None


def _s(valor: Decimal | None) -> str | None:
    return None if valor is None else str(valor.quantize(Decimal("0.01")))


def _componente(descripcion: str) -> str | None:
    m = _COMPONENTE.match(descripcion or "")
    if not m:
        return None
    palabra = m.group(1).lower()
    if palabra.startswith("administra"):
        return "ADMINISTRACION"
    if palabra.startswith("imprevisto"):
        return "IMPREVISTOS"
    return "UTILIDAD"


def _leer_xml(ubl_xml: str | bytes) -> dict[str, Any] | None:
    from services.document_parser.xml_parser.core import first, parse_xml_bytes, text, xpath
    from services.document_parser.xml_parser.parser import documento_ubl

    try:
        datos = ubl_xml.encode("utf-8") if isinstance(ubl_xml, str) else ubl_xml
        raiz, tipo_doc = documento_ubl(parse_xml_bytes(datos))
    except Exception:
        return None
    if tipo_doc not in ("Invoice", "CreditNote", "DebitNote"):
        return None

    def impuestos_de(nodo) -> list[dict[str, Any]]:
        res = []
        for ts in xpath(nodo, "./*[local-name()='TaxTotal']/*[local-name()='TaxSubtotal']"):
            cat = first(ts, ".//*[local-name()='TaxCategory']")
            res.append(
                {
                    "esquema": text(
                        first(cat, ".//*[local-name()='TaxScheme']/*[local-name()='ID']")
                    ),
                    "tarifa": _d(text(first(cat, "./*[local-name()='Percent']"))),
                    "base": _d(text(first(ts, "./*[local-name()='TaxableAmount']"))),
                    "valor": _d(text(first(ts, "./*[local-name()='TaxAmount']"))) or CERO,
                }
            )
        return res

    notas = []
    for nota in xpath(raiz, ".//*[local-name()='Note']"):
        contenido = (nota.text or "").strip()
        if contenido and len(contenido) < 2000:
            notas.append(contenido)

    lineas = []
    for ln in xpath(
        raiz,
        "./*[local-name()='InvoiceLine' or local-name()='CreditNoteLine' or local-name()='DebitNoteLine']",
    ):
        valor = _d(text(first(ln, "./*[local-name()='LineExtensionAmount']"))) or CERO
        cargos = CERO
        descuentos = CERO
        for ac in xpath(ln, "./*[local-name()='AllowanceCharge']"):
            monto = _d(text(first(ac, "./*[local-name()='Amount']"))) or CERO
            if (text(first(ac, "./*[local-name()='ChargeIndicator']")) or "").lower() == "true":
                cargos += monto
            else:
                descuentos += monto
        lineas.append(
            {
                "id": text(first(ln, "./*[local-name()='ID']")),
                "descripcion": text(
                    first(ln, ".//*[local-name()='Item']/*[local-name()='Description']")
                ),
                "cantidad": _d(
                    text(
                        first(
                            ln,
                            "./*[local-name()='InvoicedQuantity' or local-name()='CreditedQuantity']",
                        )
                    )
                ),
                "precio": _d(
                    text(first(ln, ".//*[local-name()='Price']/*[local-name()='PriceAmount']"))
                ),
                "valor": valor,
                "cargos": cargos,
                "descuentos": descuentos,
                "impuestos": impuestos_de(ln),
            }
        )

    total = first(raiz, "./*[local-name()='LegalMonetaryTotal']")

    def monto(nombre):
        return (
            _d(text(first(total, f"./*[local-name()='{nombre}']"))) if total is not None else None
        )

    return {
        "tipo_documento": tipo_doc,
        "notas": notas,
        "lineas": lineas,
        "impuestos_cabecera": impuestos_de(raiz),
        "totales": {
            "lineas": monto("LineExtensionAmount"),
            "base_impuestos": monto("TaxExclusiveAmount"),
            "con_impuestos": monto("TaxInclusiveAmount"),
            "descuentos": monto("AllowanceTotalAmount"),
            "cargos": monto("ChargeTotalAmount"),
            "a_pagar": monto("PayableAmount"),
        },
    }


def _tarifa_linea(linea: dict[str, Any]) -> Decimal:
    """Tarifa de IVA (esquema 01) de la linea; 0 si no trae IVA."""
    for imp in linea["impuestos"]:
        if imp["esquema"] == ESQUEMA_IVA and imp["tarifa"] is not None:
            return imp["tarifa"]
    return CERO


def analizar_xml(ubl_xml: str | bytes | None) -> dict[str, Any]:
    """Estructura del IVA a partir del XML UBL. Sin XML legible: tipo SIN_XML y nada inferido."""
    if not ubl_xml:
        return {
            "tipo": "SIN_XML",
            "motivo": "La factura no tiene XML guardado: no se infiere el tipo de IVA.",
            "alertas": [],
        }
    xml = _leer_xml(ubl_xml)
    if xml is None:
        return {"tipo": "SIN_XML", "motivo": "El XML no se pudo leer.", "alertas": []}

    lineas = xml["lineas"]
    alertas: list[str] = []
    por_tarifa: dict[str, dict[str, Any]] = {}
    componentes: dict[str, Decimal] = {}
    base_gravada = CERO
    valor_gravado = CERO
    reducida = False
    otros = {nombre: CERO for nombre in ESQUEMAS_NO_IVA.values()}
    detalle_lineas = []

    for ln in lineas:
        tarifa = _tarifa_linea(ln)
        base_iva = CERO
        iva_linea = CERO
        for imp in ln["impuestos"]:
            if imp["esquema"] == ESQUEMA_IVA and (imp["tarifa"] or CERO) > 0:
                base_iva += imp["base"] or CERO
                iva_linea += imp["valor"]
            elif imp["esquema"] in ESQUEMAS_NO_IVA:
                otros[ESQUEMAS_NO_IVA[imp["esquema"]]] += imp["valor"]
        valor_neto = ln["valor"] - ln["cargos"]  # los cargos de linea no son base del IVA
        clave = f"{tarifa.normalize():f}" if tarifa else "0"
        bucket = por_tarifa.setdefault(
            clave, {"lineas": 0, "valor": CERO, "base_gravable": CERO, "iva": CERO}
        )
        bucket["lineas"] += 1
        bucket["valor"] += ln["valor"]
        bucket["base_gravable"] += base_iva
        bucket["iva"] += iva_linea
        if tarifa > 0 and valor_neto:
            base_gravada += base_iva
            valor_gravado += valor_neto
            if base_iva < valor_neto * UMBRAL_AIU:
                reducida = True
            esperado = (base_iva * tarifa / 100).quantize(Decimal("0.01"))
            if abs(esperado - iva_linea) > TOLERANCIA:
                alertas.append(
                    f"Linea {ln['id']}: IVA {iva_linea} no es base {base_iva} x {tarifa} % ({esperado})."
                )
        comp = _componente(ln["descripcion"] or "")
        if comp:
            componentes[comp] = componentes.get(comp, CERO) + ln["valor"]
        detalle_lineas.append(
            {
                "id": ln["id"],
                "descripcion": (ln["descripcion"] or "")[:160],
                "cantidad": _s(ln["cantidad"]),
                "valor": _s(ln["valor"]),
                "cargos": _s(ln["cargos"]) if ln["cargos"] else None,
                "tarifa_iva": f"{tarifa.normalize():f}" if tarifa else "0",
                "base_gravable": _s(base_iva),
                "iva": _s(iva_linea),
                "componente_aiu": comp,
            }
        )

    iva_lineas = sum((v["iva"] for v in por_tarifa.values()), CERO)
    iva_cabecera = sum(
        (i["valor"] for i in xml["impuestos_cabecera"] if i["esquema"] == ESQUEMA_IVA), CERO
    )
    subtotal = xml["totales"]["lineas"]
    if subtotal is None:
        subtotal = sum((ln["valor"] for ln in lineas), CERO)
    if abs(iva_lineas - iva_cabecera) > TOLERANCIA:
        alertas.append(
            f"El IVA de las lineas ({iva_lineas}) no es el de la cabecera ({iva_cabecera})."
        )
    nota_aiu = next((n for n in xml["notas"] if _PALABRA_AIU.search(n)), "")
    tarifas_con_iva = sorted((k for k in por_tarifa if k != "0"), key=Decimal)
    hay_sin_iva = "0" in por_tarifa

    tipo = "SIN_IVA"
    motivo = "Ninguna linea trae IVA."
    if tarifas_con_iva:
        # Con la nota AIU, la utilidad puede ser la UNICA linea con IVA (A e I van sin IVA): se compara contra el contrato.
        if nota_aiu and (reducida or base_gravada < subtotal * UMBRAL_AIU):
            tipo, motivo = (
                "AIU_IVA_SOBRE_UTILIDAD",
                "Nota AIU en el XML y el IVA va sobre una base gravable menor que el valor facturado (la utilidad).",
            )
        elif nota_aiu:
            tipo, motivo = (
                "AIU_IVA_PLENO",
                "Nota AIU en el XML pero el IVA se cobro sobre TODO el valor: no es el tratamiento AIU.",
            )
        elif reducida:
            tipo, motivo = (
                "REVISAR_BASE_REDUCIDA",
                "La base gravable es menor que el valor de la linea pero el XML no trae la nota AIU: puede ser AIU o un descuento.",
            )
        elif {"ADMINISTRACION", "IMPREVISTOS", "UTILIDAD"} <= set(componentes):
            tipo, motivo = (
                "AIU_POR_DESGLOSE",
                "Las lineas traen Administracion, Imprevistos y Utilidad pero el XML no tiene la nota AIU: confirmar.",
            )
        elif any(t not in ("19", "5") for t in tarifas_con_iva):
            tipo, motivo = (
                "TARIFA_ATIPICA",
                f"Tarifa distinta de 19 % y 5 %: {', '.join(tarifas_con_iva)}.",
            )
        elif hay_sin_iva or len(tarifas_con_iva) > 1:
            tipo = "NORMAL_MIXTA"
            motivo = f"Lineas con IVA al {' y '.join(tarifas_con_iva)} %" + (
                " y lineas sin IVA (excluidas o exentas)." if hay_sin_iva else "."
            )
        else:
            tipo = "NORMAL_19" if tarifas_con_iva[0] == "19" else "NORMAL_5"
            motivo = f"Todas las lineas al {tarifas_con_iva[0]} %."

    aiu: dict[str, Any] | None = None
    if tipo.startswith("AIU") or tipo == "REVISAR_BASE_REDUCIDA" or componentes:
        no_gravado = subtotal - base_gravada
        aiu = {
            "valor_contrato": _s(subtotal),
            "base_gravable_iva": _s(base_gravada),
            "parte_no_gravada_a_mas_i": _s(no_gravado),
            "utilidad_sobre_contrato_pct": _s(base_gravada / subtotal * 100) if subtotal else None,
            "iva_cobrado": _s(iva_cabecera),
            "componentes_en_lineas": {k: _s(v) for k, v in componentes.items()} or None,
            "nota_xml": nota_aiu[:300] or None,
        }
        if componentes:
            costo_directo = sum(
                (ln["valor"] for ln in lineas if not _componente(ln["descripcion"] or "")), CERO
            )
            aiu["costo_directo"] = _s(costo_directo)
            if costo_directo:
                aiu["porcentajes_sobre_costo_directo"] = {
                    k: _s(v / costo_directo * 100) for k, v in componentes.items()
                }
            util = componentes.get("UTILIDAD")
            if (
                util is not None
                and tipo == "AIU_IVA_SOBRE_UTILIDAD"
                and abs(util - base_gravada) > TOLERANCIA
            ):
                alertas.append(
                    f"La utilidad de las lineas ({util}) no es la base gravable del IVA ({base_gravada})."
                )
        if tipo == "AIU_IVA_PLENO":
            alertas.append(
                "AIU con IVA sobre todo el valor: se mantiene como AIU tal como se emitio (el IVA cobrado es el que "
                "se declara)."
            )
            if not componentes:
                alertas.append(
                    "Las lineas no desglosan Administracion, Imprevistos y Utilidad: no se puede verificar la utilidad."
                )
        if tipo == "AIU_IVA_SOBRE_UTILIDAD" and not componentes:
            aiu["observacion"] = (
                "El XML no desglosa A, I y U en lineas: la utilidad es la base gravable declarada; "
                "A + I es el resto del contrato."
            )

    otros_valores = {k: v for k, v in otros.items() if v}
    if otros_valores:
        alertas.append(
            "Otros impuestos del XML que NO son IVA (mayor valor del gasto o del ingreso): "
            + ", ".join(f"{k} {_s(v)}" for k, v in otros_valores.items())
            + "."
        )
    return {
        "tipo": tipo,
        "motivo": motivo,
        "subtotal": _s(subtotal),
        "iva_cabecera": _s(iva_cabecera),
        "iva_lineas": _s(iva_lineas),
        "base_gravada": _s(base_gravada),
        "tarifa_efectiva_pct": _s(iva_cabecera / subtotal * 100) if subtotal else None,
        "por_tarifa": {
            k: {
                "lineas": v["lineas"],
                "valor": _s(v["valor"]),
                "base_gravable": _s(v["base_gravable"]),
                "iva": _s(v["iva"]),
            }
            for k, v in sorted(por_tarifa.items(), key=lambda kv: Decimal(kv[0]))
        },
        "otros_impuestos": {k: _s(v) for k, v in otros_valores.items()} or None,
        "aiu": aiu,
        "notas": [n[:300] for n in xml["notas"] if not n.startswith("<")][:6],
        "lineas": detalle_lineas,
        "alertas": alertas,
    }


def analizar_factura(factura) -> dict[str, Any]:
    """Analiza la factura con su XML (`anexos.ubl_xml`) y contrasta el resultado con la modalidad guardada."""
    try:
        anexos = factura.anexos
    except Exception:  # RelatedObjectDoesNotExist
        anexos = None
    resultado = analizar_xml(getattr(anexos, "ubl_xml", None))
    resultado["numero"] = factura.numero
    resultado["modalidad_guardada"] = factura.modalidad_iva
    alertas = resultado["alertas"]
    tipo = resultado["tipo"]
    if tipo != "SIN_XML":
        es_aiu_xml = tipo.startswith("AIU")
        if factura.modalidad_iva == "AIU" and not es_aiu_xml:
            alertas.append(f"La modalidad guardada es AIU pero el XML se lee como {tipo}.")
        if factura.modalidad_iva == "NORMAL" and (es_aiu_xml or tipo == "REVISAR_BASE_REDUCIDA"):
            alertas.append(f"La modalidad guardada es NORMAL pero el XML se lee como {tipo}.")
        if factura.iva_xml is not None and resultado["iva_cabecera"] is not None:
            if abs(Decimal(resultado["iva_cabecera"]) - factura.iva_xml) > TOLERANCIA:
                alertas.append(
                    f"El IVA guardado en la factura ({factura.iva_xml}) no es el del XML ({resultado['iva_cabecera']})."
                )
    return resultado
