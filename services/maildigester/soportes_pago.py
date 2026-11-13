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


# Codigos ACH de banco destino (los usa el formato "Pagos a Terceros" de los portales empresariales).
_CODIGOS_ACH = {
    "0001": "BANCO_BOGOTA",
    "0002": "BANCO_POPULAR",
    "0006": "ITAU",
    "0007": "BANCOLOMBIA",
    "0013": "BBVA",
    "0019": "SCOTIABANK_COLPATRIA",
    "0023": "BANCO_OCCIDENTE",
    "0032": "BANCO_CAJA_SOCIAL",
    "0051": "DAVIVIENDA",
    "0052": "AV_VILLAS",
}
# "Pagos a Terceros", "Pago a Proveedores Internos"...: el mismo formato de portal empresarial.
_PAGOS_A_TERCEROS = re.compile(r"tipo\s+archivo\s*:\s*pagos?\s+a\s+\w+", re.IGNORECASE)
_FECHA_EFECTIVA = re.compile(r"^\s*fecha\s+efectiva\s*$", re.IGNORECASE | re.MULTILINE)


def _lineas(texto: str) -> list[str]:
    return [linea.strip() for linea in texto.splitlines() if linea.strip()]


def _valor_tras(lineas: list[str], etiqueta: str, saltos: int = 0) -> str:
    """La linea con valor que sigue a `etiqueta` (saltando `saltos` lineas mas)."""
    for i, linea in enumerate(lineas):
        if re.fullmatch(rf"{etiqueta}\s*:?", linea, re.IGNORECASE):
            j = i + 1 + saltos
            return lineas[j] if j < len(lineas) else ""
    return ""


def _pagos_a_terceros(texto: str) -> dict:
    """
    Formato "Pagos a Terceros" de los portales empresariales: las etiquetas y los valores vienen en
    columnas, una por linea (Empresa / No. Identificacion / Fecha Efectiva / Numero Producto Origen /
    Valor Transaccion / Codigo Banco Destino ... / Numero Producto Destino / Nombre Beneficiario).
    El pagador es la empresa que cargo el archivo, no un "beneficiario". Vacio si no es ese formato.
    """
    if not (_PAGOS_A_TERCEROS.search(texto) and _FECHA_EFECTIVA.search(texto)):
        return {}
    lineas = _lineas(texto)
    datos = {
        "pagador": _valor_tras(lineas, "Empresa")[:120],
        "documento_tercero": re.sub(r"\D", "", _valor_tras(lineas, r"No\.\s*Identificaci[oó]n")),
        "sentido": "",
    }
    # Tabla principal: 6 etiquetas seguidas de sus 6 valores en el mismo orden.
    for i, linea in enumerate(lineas):
        if re.fullmatch(r"fecha\s+efectiva", linea, re.IGNORECASE) and i + 11 < len(lineas):
            valores = lineas[i + 6 : i + 12]
            fecha = _fecha(valores[0])
            if fecha:
                datos["fecha_pago"] = fecha
            datos["cuenta_origen"] = re.sub(r"\D", "", valores[1])
            monto = _a_monto(valores[2].replace("$", ""))
            if monto:
                datos["monto"] = monto
            banco = _CODIGOS_ACH.get(re.sub(r"\D", "", valores[4]).zfill(4))
            if banco:
                datos["banco"] = banco
            break
    destino = re.sub(r"\D", "", _valor_tras(lineas, r"N[uú]mero\s+Producto\s+Destino"))
    if destino:
        datos["cuenta_destino"] = destino
    # Beneficiario: el primer valor con letras despues de la cabecera "Estado" de la ultima tabla.
    for i, linea in enumerate(lineas):
        if re.fullmatch(r"estado", linea, re.IGNORECASE):
            for valor in lineas[i + 1 : i + 6]:
                if re.search(r"[A-Za-zÁÉÍÓÚÑ]{3,}", valor) and not re.fullmatch(r"[A-Z]{3}", valor):
                    datos["beneficiario"] = valor[:120]
                    break
            break
    if re.search(r"sintel", datos.get("beneficiario", ""), re.IGNORECASE):
        datos["sentido"] = ENTRADA
    return datos


def extraer_datos(texto: str, asunto: str = "", remitente: str = "") -> dict:
    """Datos del soporte leidos del texto del PDF/cuerpo. Los que no se encuentran quedan en None/''."""
    texto = texto or ""
    formato = _pagos_a_terceros(texto)
    if formato:
        datos = _extraer_generico(texto, asunto, remitente)
        datos.update({k: v for k, v in formato.items() if v not in (None, "")})
        if not formato.get("beneficiario"):
            datos["beneficiario"] = ""  # el generico toma una etiqueta como beneficiario
        return datos
    return _extraer_generico(texto, asunto, remitente)


def _extraer_generico(texto: str, asunto: str = "", remitente: str = "") -> dict:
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


# Factura citada con prefijo (FST381, fst-381, FV 12) o como "factura No. 381" (sin prefijo: solo el numero).
_FACTURA_CITADA = re.compile(
    r"\b(FST|FV|FE|FC|SETT)\s?-?\s?(\d{1,7})\b"
    r"|\bfact(?:ura)?s?\.?\s*(?:no\.?|n[°º]\.?|#|numero|número)?\s*(\d{2,7})\b",
    re.IGNORECASE,
)
_VALOR_EN_LINEA = re.compile(
    r"\$\s*([0-9]{1,3}(?:[.,][0-9]{3})+(?:[.,][0-9]{1,2})?|[0-9]+(?:[.,][0-9]{1,2})?)"
    r"|\b([0-9]{1,3}(?:[.,][0-9]{3}){1,4}(?:[.,][0-9]{1,2})?)\b"
)


_NIT_EN_LINEA = re.compile(
    r"\b(?:nit|c\.?c\.?|cedula|cédula)\b[^0-9]{0,5}[0-9][0-9.\-]{4,}", re.IGNORECASE
)


# Donde empieza el hilo citado de una respuesta/reenvio (Outlook, Gmail): lo de ahi abajo lo escribio otro.
_HILO_CITADO = re.compile(
    # "De: ... Enviado el:" en la misma linea o en la siguiente
    r"^\s*(?:De|From)\s*:[^\n]*\n?[ \t]*(?:Enviado(?: el)?|Sent|Fecha|Date)\s*:"
    r"|^\s*-{2,}\s*(?:Original Message|Mensaje original|Forwarded message|Mensaje reenviado)"
    r"|^\s*El [^\n]{5,160} escribi[oó]\s*:"
    r"|^\s*On [^\n]{5,160} wrote\s*:",
    re.IGNORECASE | re.MULTILINE,
)
# Reporte de egreso en tabla (p. ej. Fortox): ... fecha egreso, VALOR PAGADO, #factura, valor factura ...
# El valor pagado va ANTES de la factura; cada celda puede venir en su propia linea.
_FILA_EGRESO = re.compile(
    r"\b\d{2}[-/]\d{2}[-/]\d{4}\s+([0-9][0-9.,]*)\s+(FST|FV|FE|FC|SETT)\s?-?\s?(\d{1,7})\b",
    re.IGNORECASE,
)


def mensaje_propio(cuerpo: str) -> str:
    """El cuerpo sin el hilo citado (lo que escribio quien envia este correo)."""
    m = _HILO_CITADO.search(cuerpo or "")
    return (cuerpo or "")[: m.start()] if m else (cuerpo or "")


def _filas_egreso(texto: str) -> list[tuple[str, Decimal | None]]:
    if not re.search(r"valor\s+pagado", texto or "", re.IGNORECASE):
        return []
    return [
        (f"{m.group(2).upper()}{int(m.group(3))}", _a_monto(m.group(1)))
        for m in _FILA_EGRESO.finditer(texto)
    ]


def detalle_facturas(asunto: str = "", cuerpo: str = "", adjunto: str = "") -> list[dict]:
    """
    Facturas que el correo dice pagar, con el valor que les asigna cuando lo escribe en la MISMA linea
    ("FST381 $ 5.000.000") o en un reporte de egreso en tabla (valor pagado antes de la factura). Una
    factura sin valor queda con valor None: no se reparte nada a ojo. Del cuerpo solo cuenta el mensaje
    propio, no el hilo citado (ahi suele estar lo que escribio SINTEL). Si una factura aparece en varias
    fuentes, gana la primera con valor (cuerpo > asunto > adjunto).
    """
    vistos: dict[str, dict] = {}
    cuerpo = mensaje_propio(cuerpo)
    for fuente, texto in (("cuerpo", cuerpo), ("adjunto", adjunto)):
        for numero, valor in _filas_egreso(texto):
            if numero not in vistos:
                vistos[numero] = {
                    "numero": numero,
                    "valor": f"{valor:.2f}" if valor else None,
                    "fuente": fuente,
                }
    if vistos:
        return list(vistos.values())
    for fuente, texto in (("cuerpo", cuerpo), ("asunto", asunto), ("adjunto", adjunto)):
        for linea in (texto or "").splitlines():
            citas = list(_FACTURA_CITADA.finditer(linea))
            if not citas:
                continue
            for i, m in enumerate(citas):
                if m.group(1):
                    numero = f"{m.group(1).upper()}{int(m.group(2))}"
                else:
                    numero = str(int(m.group(3)))
                # el valor de esta factura: el primero entre esta cita y la siguiente
                fin = citas[i + 1].start() if i + 1 < len(citas) else len(linea)
                tramo = _NIT_EN_LINEA.sub(" ", linea[m.end() : fin])  # un NIT no es un valor
                valor = None
                for v in _VALOR_EN_LINEA.finditer(tramo):
                    valor = _a_monto(v.group(1) or v.group(2))
                    if valor:
                        break
                previo = vistos.get(numero)
                if previo is None or (previo["valor"] is None and valor):
                    vistos[numero] = {
                        "numero": numero,
                        "valor": f"{valor:.2f}" if valor else None,
                        "fuente": fuente,
                    }
    # "381" suelto es la misma factura que "FST381" si esta tambien aparece con prefijo.
    con_prefijo = {re.sub(r"\D", "", k): v for k, v in vistos.items() if not k.isdigit()}
    for numero in [k for k in vistos if k.isdigit()]:
        if numero in con_prefijo:
            suelta = vistos.pop(numero)
            if con_prefijo[numero]["valor"] is None and suelta["valor"]:
                con_prefijo[numero]["valor"] = suelta["valor"]
    return list(vistos.values())
