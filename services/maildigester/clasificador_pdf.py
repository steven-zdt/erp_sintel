"""
Clasificacion de PDF de la ingesta por correo (F3).

Un PDF NUNCA crea una factura: la fuente fiscal es el XML. Aqui solo se lee el texto de las primeras paginas para saber
si el PDF parece una factura o nota (y cual numero / CUFE trae), de modo que un documento que llego SOLO en PDF quede
visible como pendiente en vez de perderse entre los soportes de pago y demas adjuntos.
"""

from __future__ import annotations

import re
from io import BytesIO

MAX_BYTES_PDF = (
    15 * 1024 * 1024
)  # un PDF mayor se registra sin leerlo (lectura costosa y sin valor fiscal)
MAX_PAGINAS = 3  # el encabezado con el tipo, el numero y el CUFE esta en las primeras paginas

FACTURA = "FACTURA"
NOTA_CREDITO = "NOTA_CREDITO"
NOTA_DEBITO = "NOTA_DEBITO"
OTRO = "OTRO"
ILEGIBLE = "ILEGIBLE"

_NC = re.compile(r"nota\s+cr[eé]dito(\s+electr\S{0,3}nica)?", re.IGNORECASE)
_ND = re.compile(r"nota\s+d[eé]bito(\s+electr\S{0,3}nica)?", re.IGNORECASE)
_FACTURA = re.compile(r"factura\s+(electr\S{0,3}nica\s+)?de\s+venta", re.IGNORECASE)
# Documentos que NO son fiscales aunque mencionen una factura (p. ej. la cotizacion de Siigo, que aclara que
# se emite "a traves de una factura de venta electronica"): se miran en el encabezado.
_NO_FISCAL = re.compile(
    r"cotizaci[oó]n|pre-?cotizaci[oó]n|orden\s+de\s+compra|remisi[oó]n|pedido", re.IGNORECASE
)
ENCABEZADO_NO_FISCAL = 400
# Una direccion ("calle 30 SUR No D 23") no es un numero de documento.
_DIRECCION = re.compile(
    r"\b(calle|cll?|carrera|cra?|kr|avenida|av|diagonal|transversal|tv|direcci[oó]n)\b\W*[\w\s.#-]{0,30}$",
    re.IGNORECASE,
)
_ROTULO = r"(?:\bN[oº°]\.?|\bN[uú]mero)\s*:?\s*"
# Con prefijo alfanumerico y guion (GS07-000005258, FST-393), prefijo y consecutivo (FST 393) o el consecutivo de
# nota de Siigo ("No. 1- 39", que en el ERP es NC139).
_NUMERO = re.compile(
    _ROTULO + r"([A-Z]{1,6}\d{0,4}\s?-\s?\d{1,12}|[A-Z]{1,6}\s?\d{1,10})\b", re.IGNORECASE
)
_NUMERO_NOTA = re.compile(_ROTULO + r"(\d{1,3})\s?-\s?(\d{1,10})\b")
# Facturas viejas de Siigo: "Factura electronica de venta | No. 117" (solo digitos).
_NUMERO_DIGITOS = re.compile(_ROTULO + r"(\d{1,10})\b")
_FACTURA_REFERIDA = re.compile(
    r"factura\s+de\s+venta\s*:?\s*([A-Z]{1,6}\s?-?\s?\d{1,10})", re.IGNORECASE
)
# El tipo de documento esta en el encabezado: una cotizacion o una factura de tercero que menciona "nota credito" en
# sus condiciones, al pie, no es una nota.
CABECERA = 1200
_CUFE = re.compile(r"\b(?:CUFE|CUDE)\b[^0-9a-fA-F]{0,20}((?:[0-9a-fA-F]\s*){96})", re.IGNORECASE)
_CUFE_SUELTO = re.compile(r"\b[0-9a-fA-F]{96}\b")


def _arreglar_codificacion(texto: str) -> str:
    """Algunos PDF de Siigo salen con las tildes dañadas ('electrÃ³nica'): se repara si se puede."""
    if "Ã" not in texto:
        return texto
    try:
        return texto.encode("latin-1").decode("utf-8")
    except UnicodeEncodeError, UnicodeDecodeError:
        return texto


def extraer_texto(contenido: bytes) -> str:
    """Texto de las primeras paginas ('' si no se puede leer: escaneado, cifrado, corrupto o demasiado grande)."""
    if not contenido or len(contenido) > MAX_BYTES_PDF:
        return ""
    try:
        from pdfminer.high_level import extract_text

        return extract_text(BytesIO(contenido), maxpages=MAX_PAGINAS) or ""
    except Exception:
        return ""


def _sin_direcciones(patron, zona: str):
    """Primera coincidencia de `patron` en `zona` que no sea parte de una direccion."""
    for m in patron.finditer(zona):
        if not _DIRECCION.search(zona[max(0, m.start() - 40) : m.start()]):
            return m
    return None


def _numero(zona: str, tipo: str, digitos: bool = True) -> str:
    """Numero del documento: letras+consecutivo sin separadores (FST393); en una nota, el consecutivo `1- 39` es NC139."""
    m = _sin_direcciones(_NUMERO, zona)
    if m:
        valor = re.sub(r"\s+", "", m.group(1)).upper()
        return re.sub(r"^([A-Z]+)-(\d+)$", r"\1\2", valor)
    if tipo in (NOTA_CREDITO, NOTA_DEBITO):
        m = _NUMERO_NOTA.search(zona)
        if m:
            return f"{'NC' if tipo == NOTA_CREDITO else 'ND'}{m.group(1)}{m.group(2)}"
    m = _sin_direcciones(_NUMERO_DIGITOS, zona[:80]) if digitos else None
    return m.group(1) if m else ""


def clasificar_texto(texto: str) -> dict:
    """{'tipo', 'numero', 'cufe', 'motivo'} a partir del texto del PDF."""
    texto = _arreglar_codificacion(texto or "")
    if len(texto.strip()) < 20:
        return {
            "tipo": ILEGIBLE,
            "numero": "",
            "cufe": "",
            "motivo": "PDF sin texto legible (escaneado, cifrado, corrupto o muy grande)",
        }
    m_cufe = _CUFE.search(texto)
    cufe = re.sub(r"\s+", "", m_cufe.group(1)).lower() if m_cufe else ""
    if not cufe:
        suelto = _CUFE_SUELTO.search(texto)
        cufe = suelto.group(0).lower() if suelto else ""

    # La nota se mira antes que la factura: una nota credito cita la factura que corrige.
    tipo, ancla = OTRO, None
    cabecera = texto[:CABECERA]
    for candidato, patron in ((NOTA_CREDITO, _NC), (NOTA_DEBITO, _ND), (FACTURA, _FACTURA)):
        m = patron.search(cabecera)
        if m:
            tipo, ancla = candidato, m
            break
    if tipo != OTRO and not cufe and _NO_FISCAL.search(texto[:ENCABEZADO_NO_FISCAL]):
        tipo = OTRO  # cotizacion, orden de compra o remision que solo menciona una factura
    if tipo == OTRO and cufe:
        tipo = FACTURA  # trae CUFE pero el encabezado no se pudo leer: se trata como factura
    if tipo == OTRO:
        return {"tipo": OTRO, "numero": "", "cufe": "", "motivo": "PDF que no es factura ni nota"}

    zona = texto[ancla.start() : ancla.start() + 400] if ancla else texto[:600]
    numero = _numero(zona, tipo) or _numero(texto[:CABECERA], tipo, digitos=False)
    m_ref = _FACTURA_REFERIDA.search(texto[:CABECERA]) if tipo != FACTURA else None
    referida = re.sub(r"[\s-]+", "", m_ref.group(1)).upper() if m_ref else ""
    return {
        "tipo": tipo,
        "numero": numero,
        "cufe": cufe,
        "motivo": f"{tipo.replace('_', ' ').capitalize()} en PDF"
        + (f" {numero}" if numero else "")
        + (f" (corrige {referida})" if referida else "")
        + ("" if cufe else " (sin CUFE legible)"),
    }


def clasificar_pdf(contenido: bytes) -> dict:
    return clasificar_texto(extraer_texto(contenido))
