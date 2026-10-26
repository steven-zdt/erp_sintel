"""Lectura del Certificado de Existencia y Representacion Legal que expiden las Camaras de Comercio (RUES).

El PDF trae capa de texto (se genera electronicamente con firma mecanica): no hace falta OCR. Se extrae el texto
con pdfminer, se le quitan los encabezados que se repiten en cada pagina y se lee cada seccion por su titulo.
Las tablas de nombramientos (CARGO / NOMBRE / IDENTIFICACION) se leen por la posicion de las columnas, porque el
texto corrido intercala el cargo y el nombre.

Salida: dict normalizado (fechas ISO, valores numericos como cadenas decimales) mas una lista de advertencias para
lo que no se pudo leer. Un campo que no aparece en el certificado queda vacio: no se inventa.
"""

from __future__ import annotations

import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .contracts import NoEsCertificadoError, PdfInvalidoError, PdfSinTextoError

MESES = {
    nombre: i
    for i, nombre in enumerate(
        (
            "enero",
            "febrero",
            "marzo",
            "abril",
            "mayo",
            "junio",
            "julio",
            "agosto",
            "septiembre",
            "octubre",
            "noviembre",
            "diciembre",
        ),
        1,
    )
}
FECHA = r"\d{1,2}\s+de\s+[a-záéíóú]+\s+de\s+\d{4}"
GRUPOS_NIIF = {
    "I": "GRUPO_1",
    "1": "GRUPO_1",
    "II": "GRUPO_2",
    "2": "GRUPO_2",
    "III": "GRUPO_3",
    "3": "GRUPO_3",
}
TAMANOS = {
    "microempresa": "MICRO",
    "pequeña": "PEQUENA",
    "pequena": "PEQUENA",
    "mediana": "MEDIANA",
    "grande": "GRANDE",
}
TIPOS_DOCUMENTO = {
    "C.C.": "CC",
    "C.E.": "CE",
    "P.P.": "PA",
    "NIT": "NIT",
    "T.I.": "TI",
    "PEP": "PEP",
}
SIN_REPRESENTACION = re.compile(r"revisor|junta|miembro|contador", re.IGNORECASE)


def _g(patron: str, texto: str, grupo: int = 1, flags: int = 0) -> str:
    """Primer grupo del patron o '' si no aparece."""
    m = re.search(patron, texto, flags)
    return (m.group(grupo) or "").strip() if m else ""


def _colapsar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto or "").strip()


def _fecha_iso(texto: str | None) -> str:
    m = re.search(r"(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{4})", texto or "", re.IGNORECASE)
    if not m or m.group(2).lower() not in MESES:
        return ""
    try:
        return date(int(m.group(3)), MESES[m.group(2).lower()], int(m.group(1))).isoformat()
    except ValueError:
        return ""


def _decimal(texto: str | None) -> str:
    """'25.000.000,00' -> '25000000.00' (formato colombiano: punto de miles, coma decimal)."""
    limpio = re.sub(r"[^\d,.]", "", texto or "")
    if not limpio:
        return ""
    try:
        return str(Decimal(limpio.replace(".", "").replace(",", ".")))
    except InvalidOperation:
        return ""


def extraer(contenido: bytes) -> tuple[str, list]:
    """Texto del PDF (paginas separadas por \\f) y las paginas con su layout. Lanza PdfInvalido/PdfSinTexto."""
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextContainer

    if not contenido.lstrip().startswith(b"%PDF"):
        raise PdfInvalidoError("el archivo no es un PDF")
    try:
        paginas = list(extract_pages(io.BytesIO(contenido), laparams=LAParams()))
    except Exception as exc:  # noqa: BLE001 - pdfminer lanza tipos muy distintos ante un PDF danado
        raise PdfInvalidoError("no se pudo abrir el PDF") from exc
    texto = "\f".join(
        "".join(caja.get_text() for caja in pagina if isinstance(caja, LTTextContainer))
        for pagina in paginas
    )
    if len(re.sub(r"\s", "", texto)) < 200:
        raise PdfSinTextoError("el PDF no tiene texto legible (¿es una imagen escaneada?)")
    return texto, paginas


def _sin_encabezados(paginas_texto: list[str]) -> str:
    """Quita el encabezado repetido de cada pagina (hasta la linea de guiones) y el pie 'Pagina x de y'."""
    limpias = []
    for i, pagina in enumerate(paginas_texto):
        if i > 0:
            pagina = re.sub(r"\A.*?-{20,}\s*", "", pagina, count=1, flags=re.DOTALL)
        limpias.append(re.sub(r"P[áa]gina\s+\d+\s+de\s+\d+", "", pagina))
    return "\n".join(limpias)


def _seccion(texto: str, titulo: str, siguientes: tuple[str, ...]) -> str:
    """Texto entre la linea `titulo` y la primera de las lineas `siguientes` que aparezca despues."""
    ini = re.search(rf"^\s*{titulo}\s*$", texto, re.MULTILINE)
    if not ini:
        return ""
    resto = texto[ini.end() :]
    fin = len(resto)
    for sig in siguientes:
        m = re.search(rf"^\s*{sig}\s*$", resto, re.MULTILINE)
        if m:
            fin = min(fin, m.start())
    return _colapsar(resto[:fin])


def _capital(texto: str, nombre: str) -> dict[str, str]:
    m = re.search(
        rf"\*\s*CAPITAL {nombre}\s*\*\s*Valor\s*:\s*\$?([\d.,]+)\s*No\. de acciones\s*:\s*([\d.,]+)"
        r"\s*Valor nominal\s*:\s*\$?([\d.,]+)",
        texto,
        re.IGNORECASE,
    )
    if not m:
        return {"valor": "", "acciones": "", "valor_nominal": ""}
    return {"valor": _decimal(m[1]), "acciones": _decimal(m[2]), "valor_nominal": _decimal(m[3])}


def _filas_nombramientos(paginas: list) -> list[dict[str, str]]:
    """Filas CARGO / NOMBRE / IDENTIFICACION leidas por columnas (la x del encabezado de la tabla)."""
    from pdfminer.layout import LTChar, LTTextContainer, LTTextLine

    filas: list[dict[str, str]] = []

    def cerrar(fila):
        if fila:
            filas.append({k: _colapsar(" ".join(v)) for k, v in fila.items()})

    for pagina in paginas:
        lineas = []
        for caja in pagina:
            if isinstance(caja, LTTextContainer):
                for linea in caja:
                    if isinstance(linea, LTTextLine):
                        lineas.append(
                            (
                                linea.y0,
                                [(c.x0, c.get_text()) for c in linea if isinstance(c, LTChar)],
                            )
                        )
        lineas.sort(key=lambda t: -t[0])
        x_nombre = x_ident = None
        fila = None
        for _y, chars in lineas:
            texto = "".join(c for _x, c in chars)
            if re.search(r"CARGO\s+NOMBRE\s+IDENTIFICACI", texto):
                x_nombre = chars[texto.index("NOMBRE")][0] - 2
                x_ident = chars[texto.index("IDENTIFICACI")][0] - 2
                cerrar(fila)
                fila = None
                continue
            if x_nombre is None:
                continue
            if re.search(r"RECURSOS CONTRA", texto) or (
                re.fullmatch(r"[A-ZÁÉÍÓÚ ]{12,}", texto.strip()) and not re.search(r"\d", texto)
            ):
                cerrar(fila)
                x_nombre = x_ident = fila = None
                continue
            col = {"cargo": "", "nombre": "", "identificacion": ""}
            for x, c in chars:
                col[
                    "identificacion" if x >= x_ident else "nombre" if x >= x_nombre else "cargo"
                ] += c
            if re.search(
                r"\d{5,}", col["identificacion"]
            ):  # una fila nueva empieza donde hay un documento
                cerrar(fila)
                fila = {"cargo": [], "nombre": [], "identificacion": []}
            if fila is not None:
                for clave, valor in col.items():
                    if valor.strip():
                        fila[clave].append(valor)
        cerrar(fila)
    return filas


def _persona(fila: dict[str, str]) -> dict[str, str]:
    m = re.match(
        r"(C\.C\.|C\.E\.|P\.P\.|NIT|T\.I\.|PEP)\s*(?:No\.?)?\s*([\d.]+)", fila["identificacion"]
    )
    return {
        "cargo": fila["cargo"],
        "nombre": fila["nombre"],
        "tipo_documento": TIPOS_DOCUMENTO.get(m[1], "") if m else "",
        "documento": re.sub(r"\D", "", m[2]) if m else "",
    }


def _acta(texto: str) -> dict[str, str]:
    m = re.search(
        rf"Por\s+(?P<doc>(?:Acta|Escritura|Documento|Oficio)[^,]*?)\s+del?\s+(?P<fecha>{FECHA}),\s*de\s+(?P<organo>[^,]+),"
        rf"\s*inscrit[ao].*?el\s+(?P<insc>{FECHA})\s+con\s+el\s+No\.\s*(?P<num>\d+)\s+del\s+Libro\s+(?P<libro>\w+)",
        texto,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return {}
    return {
        "documento": _colapsar(m["doc"]),
        "fecha": _fecha_iso(m["fecha"]),
        "organo": _colapsar(m["organo"]),
        "fecha_inscripcion": _fecha_iso(m["insc"]),
        "numero_inscripcion": m["num"],
        "libro": m["libro"],
    }


def leer_certificado(contenido: bytes) -> dict[str, Any]:
    """Lee el PDF y devuelve {"datos": {...}, "advertencias": [...]}."""
    crudo, paginas = extraer(contenido)
    plano = re.sub(r"[ \t]+", " ", crudo)
    if not re.search(
        r"CERTIFICADO\s+DE\s+EXISTENCIA\s+Y\s+REPRESENTACI", plano, re.IGNORECASE
    ) or not re.search(r"C[áa]mara de Comercio", plano, re.IGNORECASE):
        raise NoEsCertificadoError(
            "el documento no es un Certificado de Existencia y Representación Legal"
        )

    texto = _sin_encabezados(plano.split("\f"))
    una_linea = plano.replace("\n", " ")
    advertencias: list[str] = []

    nit = re.search(r"Nit:\s*([\d.]+)\s*(\d)?", plano)
    constitucion = _seccion(texto, "CONSTITUCI[ÓO]N", ("T[ÉE]RMINO DE DURACI[ÓO]N",))
    duracion = _seccion(texto, "T[ÉE]RMINO DE DURACI[ÓO]N", ("OBJETO SOCIAL",))
    otras = _g(r"Otras actividades\s*C[óo]digo CIIU:\s*([\d, ]+)", plano)
    anio_renovado = _g(r"[ÚU]ltimo a[ñn]o renovado:\s*(\d{4})", plano)
    dias = _g(r"durante (\d+) d[ií]as calendario", plano)

    personas = [_persona(f) for f in _filas_nombramientos(paginas)]
    representantes = [
        p
        for p in personas
        if re.search(r"representante\s+legal", p["cargo"], re.IGNORECASE)
        and not SIN_REPRESENTACION.search(p["cargo"])
    ]
    principal = next(
        (p for p in representantes if not re.search("suplente", p["cargo"], re.IGNORECASE)), None
    )
    suplente = next(
        (p for p in representantes if re.search("suplente", p["cargo"], re.IGNORECASE)), None
    )
    if principal is None:
        advertencias.append("No se pudo leer el representante legal principal: revísalo en el PDF.")

    datos = {
        "camara": _g(r"C[áa]mara de Comercio de ([^\n]+)", plano),
        "fecha_expedicion": _fecha_iso(
            _g(rf"Fecha Expedici[óo]n:\s*({FECHA})", plano, flags=re.IGNORECASE)
        ),
        "recibo": _g(r"Recibo No\.\s*(\S+)", plano),
        "codigo_verificacion": _g(r"C[ÓO]DIGO DE VERIFICACI[ÓO]N\s*(\S+)", plano),
        "dias_verificacion": int(dias) if dias else None,
        "razon_social": _g(r"Raz[óo]n social:\s*(.+)", plano),
        "nit": re.sub(r"\D", "", nit[1]) if nit else "",
        "dv": (nit[2] or "") if nit else "",
        "domicilio": _g(r"Domicilio principal:\s*(.+)", plano),
        "matricula": {
            "numero": _g(r"Matr[íi]cula No\.\s*(\d+)", plano),
            "fecha": _fecha_iso(_g(r"Fecha de matr[íi]cula:\s*(.+)", plano)),
            "ultimo_anio_renovado": int(anio_renovado) if anio_renovado else None,
            "fecha_renovacion": _fecha_iso(_g(r"Fecha de renovaci[óo]n:\s*(.+)", plano)),
        },
        "grupo_niif": GRUPOS_NIIF.get(
            _g(r"Grupo NIIF:\s*Grupo\s+(III|II|I|\d)", plano, flags=re.IGNORECASE).upper(), ""
        ),
        "ubicacion": {
            "direccion": _g(r"Direcci[óo]n del domicilio principal:\s*(.+)", plano),
            "municipio": _g(r"Municipio:\s*(.+)", plano),
            "email": _g(r"Correo electr[óo]nico:\s*(\S+)", plano),
            "telefonos": re.findall(r"Tel[ée]fono comercial \d:\s*(\d+)", plano),
            "direccion_notificacion": _g(
                r"Direcci[óo]n para notificaci[óo]n judicial:\s*(.+)", plano
            ),
            "email_notificacion": _g(r"Correo electr[óo]nico de notificaci[óo]n:\s*(\S+)", plano),
            "notificacion_por_email": bool(re.search(r"\bSI\s+autoriz", plano)),
        },
        "constitucion": {"descripcion": constitucion, "fecha": _fecha_iso(constitucion)},
        "duracion": {
            "texto": duracion,
            "indefinida": "indefinida" in duracion.lower(),
            "disuelta": not re.search(r"no se encuentra disuelta", duracion, re.IGNORECASE),
        },
        "objeto_social": _seccion(texto, "OBJETO SOCIAL", ("CAPITAL",)),
        "capital": {
            nombre.lower(): _capital(texto, nombre)
            for nombre in ("AUTORIZADO", "SUSCRITO", "PAGADO")
        },
        "representacion_legal": _seccion(
            texto, "REPRESENTACI[ÓO]N LEGAL", ("FACULTADES Y LIMITACIONES DEL REPRESENTANTE LEGAL",)
        ),
        "facultades": _seccion(
            texto, "FACULTADES Y LIMITACIONES DEL REPRESENTANTE LEGAL", ("NOMBRAMIENTOS",)
        ),
        "nombramiento_acta": _acta(texto),
        "personas": personas,
        "representante_legal": principal,
        "suplente": suplente,
        "actividades": {
            "principal": _g(r"Actividad principal\s*C[óo]digo CIIU:\s*(\d{4})", plano),
            "secundaria": _g(r"Actividad secundaria\s*C[óo]digo CIIU:\s*(\d{4})", plano),
            "otras": [c for c in re.split(r"[,\s]+", otras) if c],
            "mayor_ingreso": _g(
                r"mayores ingresos en el\s*per[ií]odo\s*-\s*CIIU\s*:\s*(\d{4})", una_linea
            ),
        },
        "tamano_empresarial": TAMANOS.get(
            _g(
                r"el\s+tama[ñn]o\s+de\s+la\s+empresa\s+es\s+(\w+)", una_linea, flags=re.IGNORECASE
            ).lower(),
            "",
        ),
        "ingresos_actividad_ordinaria": _decimal(
            _g(r"Ingresos por actividad ordinaria\s*\$\s*([\d.,]+)", plano)
        ),
        "rit": {
            "fecha_inscripcion": _fecha_iso(
                _g(
                    rf"RIT.*?fecha de inscripci[óo]n\s*:\s*({FECHA})",
                    una_linea,
                    flags=re.IGNORECASE,
                )
            ),
            "fecha_envio_planeacion": _fecha_iso(
                _g(rf"Planeaci[óo]n\s*:\s*({FECHA})", una_linea, flags=re.IGNORECASE)
            ),
        },
        "recursos_en_curso": not re.search(
            r"NO se encuentra\s+en curso ning[úu]n recurso", una_linea, re.IGNORECASE
        ),
    }
    for etiqueta, valor in (
        ("la fecha de expedición", datos["fecha_expedicion"]),
        ("el NIT", datos["nit"]),
        ("la matrícula mercantil", datos["matricula"]["numero"]),
        ("el grupo NIIF", datos["grupo_niif"]),
    ):
        if not valor:
            advertencias.append(f"No se pudo leer {etiqueta}.")
    return {"datos": datos, "advertencias": advertencias}
