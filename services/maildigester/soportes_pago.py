"""
Soportes de pago en el correo: comprobantes de pago/transferencia, desprendibles y soportes que dejan ver
de que cuenta salio o a cual entro un dinero (insumo de la conciliacion bancaria).

Solo clasifica y extrae datos de texto; no toca la BD ni el buzon. Las heuristicas son deliberadamente
conservadoras: un dato que no se puede leer queda vacio, nunca se inventa.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

COMPROBANTE_PAGO = "COMPROBANTE_PAGO"
DESPRENDIBLE = "DESPRENDIBLE"
SOPORTE_PAGO = "SOPORTE_PAGO"
NO_APLICA = ""

_DESPRENDIBLE = re.compile(
    r"desprendible|comprobante\s+de\s+n[oó]mina|volante\s+de\s+pago|colilla", re.IGNORECASE
)
_COMPROBANTE = re.compile(
    r"comprobante\s+de\s+(pago|transferencia|consignaci[oó]n|dep[oó]sito|egreso)|"
    r"transferencia\s+(exitosa|realizada|aprobada)|pago\s+(exitoso|realizado|aprobado|recibido)|"
    r"notificaci[oó]n\s+de\s+pago|constancia\s+de\s+(pago|transferencia)|recibo\s+de\s+(pago|caja)|"
    r"consignaci[oó]n|abono\s+(a\s+su\s+cuenta|recibido)|dep[oó]sito\s+recibido|transacci[oó]n\s+(exitosa|aprobada)|"
    r"reporte\s+de\s+pago|pago\s+en\s+tr[aá]mite",
    re.IGNORECASE,
)
# Un aviso de pago rechazado, fallido o cancelado no es un soporte.
_NO_EXITOSO = re.compile(
    r"rechazad|fallid|declinad|no\s+aprobad|cancelad|c[oó]digo\s+de\s+verificaci[oó]n", re.I
)
_SOPORTE = re.compile(r"soporte\s+de\s+(pago|transferencia)|\bPSE\b|\bpago\b", re.IGNORECASE)

BANCOS = {
    "BANCOLOMBIA": r"bancolombia|nequi",
    "DAVIVIENDA": r"davivienda|daviplata",
    "BANCO_BOGOTA": r"banco\s+de\s+bogot[aá]",
    "BBVA": r"\bbbva\b",
    "BANCO_OCCIDENTE": r"banco\s+de\s+occidente",
    "BANCO_POPULAR": r"banco\s+popular",
    "AV_VILLAS": r"av\s*villas",
    "ITAU": r"\bita[uú]\b",
    "SCOTIABANK_COLPATRIA": r"colpatria|scotiabank",
    "BANCO_CAJA_SOCIAL": r"caja\s+social",
    "NU_BANK": r"\bnu\s*(bank|colombia)\b",
    "PSE_ACH": r"\bpse\b|\bach\b",
}

_MONTO = re.compile(
    r"(?:valor(?:\s+(?:total|pagado|transferido|del\s+pago|de\s+la\s+transferencia))?|monto|total\s+pagado|"
    r"importe|\bpago(?=\s*:\s*COP))"
    r"\s*:?\s*(?:COP)?\s*\$?\s*([0-9]{1,3}(?:[.,][0-9]{3})*(?:[.,][0-9]{1,2})?|[0-9]+(?:[.,][0-9]{1,2})?)",
    re.IGNORECASE,
)
_MONTO_SIGNO = re.compile(r"\$\s*([0-9]{1,3}(?:[.,][0-9]{3})+(?:[.,][0-9]{1,2})?)")
_FECHA_ISO = re.compile(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b")
_FECHA_DMY = re.compile(r"\b(\d{1,2})[-/](\d{1,2})[-/](20\d{2})\b")
_CUENTA_ORIGEN = re.compile(
    r"(?:cuenta|producto|desde)\s+(?:de\s+)?(?:origen|d[eé]bito|ordenante|pagadora)[^0-9]{0,40}"
    r"([0-9][0-9\-\s*xX]{5,24}[0-9])",
    re.IGNORECASE,
)
_CUENTA_DESTINO = re.compile(
    r"(?:cuenta|producto|hacia)\s+(?:de\s+)?(?:destino|cr[eé]dito|beneficiari[ao]|receptora)[^0-9]{0,40}"
    r"([0-9][0-9\-\s*xX]{5,24}[0-9])",
    re.IGNORECASE,
)
_CUENTA_NUMERO = re.compile(
    r"n[uú]mero\s+de\s+la\s+cuenta\s*:?\s*([0-9*xX][0-9*xX\-\s]{3,24}[0-9])", re.IGNORECASE
)
_BANCO_DESTINO = re.compile(r"banco\s+destino\s*:?\s*[0-9]*\s*([^\n\r]+)", re.IGNORECASE)
_PAGADOR = re.compile(
    r"(?:cliente\s+pagador|ordenante|pagador)\s*:?\s*0*([0-9]{5,15})?\s*([A-Za-zÁÉÍÓÚÑ][^\n\r]{3,80})",
    re.IGNORECASE,
)
_BENEFICIARIO_PAGO = re.compile(
    r"beneficiari[ao]\s+del\s+pago\s*:?\s*[*\d]*\s*([A-Za-zÁÉÍÓÚÑ][^\n\r]{3,70})", re.IGNORECASE
)
_FACTURAS = re.compile(r"\b(FST|FV|FE|FC|SETT)\s?-?\s?(\d{1,7})\b")
_REFERENCIA = re.compile(
    r"(?:n[uú]mero\s+de\s+(?:aprobaci[oó]n|comprobante|referencia|transacci[oó]n|autorizaci[oó]n)|"
    r"referencia|\bcus\b|c[oó]digo\s+de\s+aprobaci[oó]n|no\.\s*de\s+(?:aprobaci[oó]n|comprobante))"
    r"\s*:?\s*#?\s*([A-Za-z0-9\-]{4,30})",
    re.IGNORECASE,
)
_BENEFICIARIO = re.compile(
    r"(?:beneficiari[ao]|nombre\s+del\s+beneficiari[ao]|destinatari[ao]|pagado\s+a)\s*:?\s*"
    r"([A-ZÁÉÍÓÚÑa-záéíóúñ][^\n\r]{3,70})",
    re.IGNORECASE,
)
_NIT = re.compile(r"(?:nit|c\.?c\.?|identificaci[oó]n)\s*:?\s*([0-9][0-9.\-]{5,14})", re.IGNORECASE)


def clasificar(asunto: str, nombres_adjuntos: list[str], texto: str = "") -> tuple[str, str]:
    """(clase, motivo). Clase vacia si no parece un soporte de pago."""
    if _NO_EXITOSO.search(asunto or ""):
        return NO_APLICA, ""
    zonas = {
        "el asunto": asunto or "",
        "el nombre del adjunto": " ".join(nombres_adjuntos or []),
        "el contenido": (texto or "")[:1500],
    }
    for patron, clase in ((_DESPRENDIBLE, DESPRENDIBLE), (_COMPROBANTE, COMPROBANTE_PAGO)):
        for zona, valor in zonas.items():
            m = patron.search(valor)
            if m:
                return clase, f"'{m.group(0).lower()}' en {zona}"
    # "pago" a secas solo cuenta en el asunto o el adjunto (en el cuerpo seria demasiado ruidoso).
    for zona in ("el asunto", "el nombre del adjunto"):
        m = _SOPORTE.search(zonas[zona])
        if m:
            return SOPORTE_PAGO, f"'{m.group(0).lower()}' en {zona}"
    return NO_APLICA, ""


def _a_monto(texto: str) -> Decimal | None:
    s = texto.strip()
    if not s:
        return None
    # "1.234.567,89" / "1,234,567.89" / "1.234.567" / "1234567"
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif s.count(",") > 1 or s.count(".") > 1:
        s = s.replace(",", "").replace(".", "")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        entero, _, resto = s.partition(sep)
        s = entero + resto if len(resto) == 3 else entero + "." + resto
    try:
        valor = Decimal(s)
    except InvalidOperation:
        return None
    return valor if valor > 0 else None


def _fecha(texto: str) -> date | None:
    for m in _FECHA_ISO.finditer(texto):
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
    for m in _FECHA_DMY.finditer(texto):
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
    return None


def detectar_banco(*textos: str) -> str:
    junto = " ".join(t for t in textos if t)
    for codigo, patron in BANCOS.items():
        if re.search(patron, junto, re.IGNORECASE):
            return codigo
    return ""


def _limpia_cuenta(valor: str | None) -> str:
    return re.sub(r"\s+", "", valor or "").strip("-")


ENTRADA = "ENTRADA"
SALIDA = "SALIDA"
_PSE_O_PROVEEDOR = re.compile(
    r"achcolombia|mercadopago|colombiahosting|ccb\.org|datos\s+de\s+tu\s+transacci[oó]n",
    re.IGNORECASE,
)


def _sentido(texto: str, remitente: str) -> str:
    """ENTRADA si el beneficiario es la empresa (un cliente nos pago); SALIDA si es un pago de la empresa."""
    if re.search(r"beneficiari[ao][^\n\r]{0,80}sintel", texto, re.IGNORECASE):
        return ENTRADA
    if _PSE_O_PROVEEDOR.search(f"{remitente} {texto[:3000]}"):
        return SALIDA
    return ""


def extraer_datos(texto: str, asunto: str = "", remitente: str = "") -> dict:
    """Datos del soporte leidos del texto del PDF/cuerpo. Los que no se encuentran quedan en None/''."""
    texto = texto or ""
    monto = None
    for patron in (_MONTO, _MONTO_SIGNO):
        for m in patron.finditer(texto):
            monto = _a_monto(m.group(1))
            if monto:
                break
        if monto:
            break
    ref = _REFERENCIA.search(texto)
    ben = _BENEFICIARIO_PAGO.search(texto) or _BENEFICIARIO.search(texto)
    pagador = _PAGADOR.search(texto)
    nit = _NIT.search(texto)
    origen = _CUENTA_ORIGEN.search(texto)
    destino = _CUENTA_DESTINO.search(texto) or _CUENTA_NUMERO.search(texto)
    banco_destino = _BANCO_DESTINO.search(texto)
    facturas = sorted({f"{p}{n}" for p, n in _FACTURAS.findall(texto)})
    documento = nit.group(1).strip(".-") if nit else ""
    nombre_pagador = ""
    if pagador:
        nombre_pagador = re.sub(r"\s+", " ", pagador.group(2)).strip()[:120]
        documento = pagador.group(1) or documento
    return {
        "banco": detectar_banco(banco_destino.group(1) if banco_destino else "")
        or detectar_banco(remitente, asunto, texto[:3000]),
        "sentido": _sentido(texto, remitente),
        "pagador": nombre_pagador,
        "facturas": ", ".join(facturas)[:120],
        "monto": monto,
        "fecha_pago": _fecha(texto),
        "referencia": ref.group(1) if ref else "",
        "cuenta_origen": _limpia_cuenta(origen.group(1)) if origen else "",
        "cuenta_destino": _limpia_cuenta(destino.group(1)) if destino else "",
        "beneficiario": (ben.group(1).strip()[:120] if ben else ""),
        "documento_tercero": documento,
    }


def enmascarar_cuenta(cuenta: str) -> str:
    """'12345678901' -> '*******8901' (para mostrar en pantalla)."""
    c = cuenta or ""
    return c if len(c) <= 4 else "*" * (len(c) - 4) + c[-4:]
