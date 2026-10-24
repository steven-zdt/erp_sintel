"""
Parser por zonas del RUT (formulario 001 de la DIAN) a partir de la salida del OCR.

Funcion pura (sin Django ni OCR): recibe las paginas reconocidas por `ocr_worker.paginas` y, opcionalmente, un
`leer_zonas(zonas) -> {id: [{c, conf, x0, x1}]}` para la segunda pasada (casillas de digitos). Devuelve el
resultado normalizado (esquema 1.0) con la confianza de cada campo y las advertencias para revision humana.

Estrategia (ver PLAN_RUT_DIGEST.md): cada valor se busca debajo (o a la derecha) de su etiqueta numerada; los
campos de digitos se releen recortando la zona; todo se valida con DV, calendario y catalogos.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .catalogos import RESPONSABILIDADES, TIPOS_DOCUMENTO
from .contracts import ESQUEMA_VERSION, EstadoDigest, NoEsRutError, ResultadoRut
from .esquema import validar
from .validators import calcular_dv, ciiu_valido

LeerZonas = Callable[[list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]

ANCHO_BASE = 2550  # ancho de pagina a 300 dpi con el que se calibro la geometria del formulario
UMBRAL_CONFIANZA = 0.90
FACTOR_ESPACIO = (
    0.26  # hueco entre caracteres (en anchos de caracter) que se interpreta como espacio
)

ENCABEZADOS = {
    "identificacion",
    "ubicacion",
    "clasificacion",
    "actividadeconomica",
    "ocupacion",
    "actividadprincipal",
    "actividadsecundaria",
    "otrasactividades",
    "responsabilidadescalidadesyatributos",
    "usuariosaduaneros",
    "exportadores",
    "representacion",
    "parausoexclusivodeladian",
    "dian",
    "espacioreservadoparaladian",
}
CONFUSIONES = {"1": "47", "4": "1", "7": "1", "3": "8", "8": "30", "0": "8", "5": "6", "6": "5"}
LETRA_A_DIGITO = {
    "n": "0",
    "o": "0",
    "O": "0",
    "D": "0",
    "l": "1",
    "I": "1",
    "i": "1",
    "|": "1",
    "S": "5",
    "B": "8",
}
_MESES_PM = {"AM": 0, "PM": 12}


@dataclass
class Frag:
    texto: str
    conf: float
    x0: int
    y0: int
    x1: int
    y1: int
    chars: list[dict[str, Any]] = field(default_factory=list)
    pagina: int = 0
    etiqueta: int | None = None  # numero de casilla si es una etiqueta ("35.Razon social")

    @property
    def norma(self) -> str:
        return norm(self.texto)


def norm(texto: str) -> str:
    s = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def espaciar(f: Frag, factor: float | None = FACTOR_ESPACIO) -> str:
    """Reinserta los espacios que el OCR pierde, usando los huecos entre caracteres."""
    cs = f.chars
    if factor is None or " " in f.texto or len(cs) < 2 or "".join(c["c"] for c in cs) != f.texto:
        return f.texto  # el OCR ya separo palabras (o no hay posiciones fiables): no se toca
    anchos = [c["x1"] - c["x0"] for c in cs if c["x1"] > c["x0"]]
    if not anchos:
        return f.texto
    umbral = factor * (sum(anchos) / len(anchos))
    salida = [cs[0]["c"]]
    for a, b in zip(cs, cs[1:], strict=False):
        if b["x0"] - a["x1"] > umbral:
            salida.append(" ")
        salida.append(b["c"])
    return "".join(salida)


def normalizar_lugar(texto: str | None) -> str | None:
    """Bogota,D.C. -> Bogota, D.C. (el OCR pierde los espacios de nombres de lugares)."""
    if not texto:
        return texto
    return re.sub(r"(?<=[a-z])(?=D\.C\.)", " ", re.sub(r",(?=\S)", ", ", texto))


def limpiar_digitos(texto: str) -> str:
    """Convierte confusiones tipicas del OCR (n->0, l->1...) y descarta el resto de caracteres."""
    return "".join(LETRA_A_DIGITO.get(c, c) for c in texto if c.isdigit() or c in LETRA_A_DIGITO)


def fecha_desde_digitos(d: str) -> tuple[str | None, bool]:
    """AAAAMMDD -> ISO. Si no es valida, busca la unica correccion por confusion de un digito."""

    def valida(x: str) -> str | None:
        try:
            f = date(int(x[:4]), int(x[4:6]), int(x[6:8]))
        except ValueError:
            return None
        return f.isoformat() if 1950 <= f.year <= 2100 else None

    if len(d) != 8:
        return None, False
    if (iso := valida(d)) is not None:
        return iso, False
    candidatas = {
        iso
        for i, ch in enumerate(d)
        for alt in CONFUSIONES.get(ch, "")
        if (iso := valida(d[:i] + alt + d[i + 1 :])) is not None
    }
    return (candidatas.pop(), True) if len(candidatas) == 1 else (None, False)


# ---------------------------------------------------------------------------------- lectura de paginas
_ETIQUETA = re.compile(r"^\s*(\d{1,3})\s*\.\s*([A-Za-zÁ-ú].*)$")
_VALOR_Y_ETIQUETA = re.compile(r"^(\d{4,})\s*\.\s*([A-Za-zÁ-ú].*)$")  # "319656179745.Telefono2"


def _frags(pagina: dict[str, Any]) -> list[Frag]:
    escala = ANCHO_BASE / (pagina.get("ancho") or ANCHO_BASE)
    salida: list[Frag] = []
    for r in pagina["fragmentos"]:
        x0, y0, x1, y1 = (int(v * escala) for v in r["caja"])
        chars = [
            {"c": c["c"], "x0": int(c["x0"] * escala), "x1": int(c["x1"] * escala)}
            for c in r.get("chars", [])
        ]
        f = Frag(r["texto"], r["conf"], x0, y0, x1, y1, chars, pagina["numero"])
        if m := _VALOR_Y_ETIQUETA.match(f.texto):  # valor pegado a la etiqueta siguiente
            digitos, resto = m.group(1), m.group(2)
            valor, num = digitos[:-2], digitos[-2:]
            corte = x0 + int((x1 - x0) * len(valor) / max(len(f.texto), 1))
            salida.append(Frag(valor, f.conf, x0, y0, corte, y1, [], pagina["numero"]))
            salida.append(
                Frag(f"{num}.{resto}", f.conf, corte, y0, x1, y1, [], pagina["numero"], int(num))
            )
        elif m := _ETIQUETA.match(f.texto):
            f.etiqueta = int(m.group(1))
            salida.append(f)
        else:
            salida.append(f)
    return salida


class _Pagina:
    def __init__(self, datos: dict[str, Any]) -> None:
        self.numero = datos["numero"]
        self.frags = _frags(datos)
        self.etiquetas = sorted(
            (f for f in self.frags if f.etiqueta is not None), key=lambda f: (f.y0, f.x0)
        )

    def etiqueta(self, num: int, indice: int = 0) -> Frag | None:
        lista = [f for f in self.etiquetas if f.etiqueta == num]
        return lista[indice] if len(lista) > indice else None

    def limite_x(self, et: Frag) -> int:
        a_la_derecha = [
            o.x0
            for o in self.etiquetas
            if o is not et and abs(o.y0 - et.y0) < 25 and o.x0 > et.x0 + 20
        ]
        # margen: el valor de una casilla puede empezar un poco a la izquierda de su etiqueta
        return min(a_la_derecha) - 20 if a_la_derecha else ANCHO_BASE

    def valores(self, et: Frag, alto: int = 130) -> list[Frag]:
        """Fragmentos que pertenecen a la etiqueta: debajo (misma columna) o a su derecha (misma fila)."""
        xmax = self.limite_x(et)
        propios = []
        for f in self.frags:
            if f.etiqueta is not None or f.norma in ENCABEZADOS:
                continue
            debajo = et.y1 - 12 <= f.y0 <= et.y1 + alto and f.x0 >= et.x0 - 20 and f.x0 < xmax
            a_la_derecha = abs(f.y0 - et.y0) <= 25 and f.x0 >= et.x1 - 5 and f.x0 < xmax
            if not (debajo or a_la_derecha):
                continue
            # un valor a la derecha de OTRA etiqueta en su misma fila pertenece a esa etiqueta
            if any(
                o is not et
                and abs(o.y0 - f.y0) < 30
                and o.x1 <= f.x0 + 5
                and o.x0 > et.x0 - 20
                and o.y0 > et.y0 + 15
                for o in self.etiquetas
            ):
                continue
            # descartar si otra etiqueta queda entre la nuestra y el fragmento (misma columna)
            if any(
                o is not et
                and o.y0 > et.y0 + 20
                and o.y1 <= f.y0 + 10
                and o.x0 - 20 <= f.x0 < self.limite_x(o)
                for o in self.etiquetas
            ):
                continue
            propios.append(f)
        return sorted(propios, key=lambda f: (f.y0 // 40, f.x0))


# ---------------------------------------------------------------------------------- extraccion
class _Extractor:
    def __init__(self, paginas: list[dict[str, Any]], leer_zonas: LeerZonas | None) -> None:
        self.paginas = [_Pagina(p) for p in paginas]
        self.leer_zonas = leer_zonas
        self.confianza: dict[str, float] = {}
        self.advertencias: list[str] = []
        self.errores: list[str] = []
        self._zonas: list[dict[str, Any]] = []
        self._lecturas: dict[str, list[dict[str, Any]]] = {}

    # --- utilidades
    def pagina_con(self, num: int) -> _Pagina | None:
        return next((p for p in self.paginas if p.etiqueta(num) is not None), None)

    def texto(
        self, frags: list[Frag], campo: str, factor: float | None = FACTOR_ESPACIO
    ) -> str | None:
        """Texto del campo. `factor` es la sensibilidad para reinsertar espacios (None = texto crudo del OCR)."""
        if not frags:
            return None
        self.confianza[campo] = round(min(f.conf for f in frags), 3)
        return " ".join(espaciar(f, factor).strip() for f in frags).strip() or None

    def digitos(self, frags: list[Frag], campo: str) -> str:
        if frags:
            self.confianza[campo] = round(min(f.conf for f in frags), 3)
        return "".join(limpiar_digitos(f.texto) for f in sorted(frags, key=lambda f: f.x0))

    def pedir_zona(self, id_: str, pag: _Pagina, caja: tuple[int, int, int, int]) -> None:
        self._zonas.append({"id": id_, "pagina": pag.numero, "caja": list(caja)})

    def resolver_zonas(self) -> None:
        if self._zonas and self.leer_zonas:
            self._lecturas = self.leer_zonas(self._zonas)

    def lectura(self, id_: str) -> tuple[str, float] | None:
        letras = self._lecturas.get(id_)
        if not letras:
            return None
        return limpiar_digitos("".join(t["c"] for t in letras)), min(t["conf"] for t in letras)


def _texto_y_codigo(
    ext: _Extractor, frags: list[Frag], campo: str, factor: float | None = None
) -> tuple[str | None, str | None]:
    """Casillas con descripcion + codigo ("COLOMBIA" y "169"): separa el texto del codigo numerico."""
    codigos = [f for f in frags if f.norma.isdigit()]
    textos = [f for f in frags if not f.norma.isdigit()]
    codigo = "".join(f.texto for f in sorted(codigos, key=lambda f: f.x0)) or None
    return ext.texto(textos, campo, factor), codigo


def _nit_y_dv(
    ext: _Extractor, leido_p1: str, lectura: tuple[str, float] | None
) -> tuple[str | None, int | None, float]:
    """Decide NIT y DV combinando la pasada 1 y la lectura de zona; el DV se comprueba con el algoritmo DIAN."""
    candidatos = [(lectura[0], lectura[1])] if lectura else []
    candidatos.append((leido_p1, ext.confianza.get("identificacion.nit", 0.0)))
    for digitos, conf in candidatos:
        if 8 <= len(digitos) <= 16 and calcular_dv(digitos[:-1]) == int(digitos[-1]):
            return digitos[:-1], int(digitos[-1]), conf
    for digitos, conf in candidatos:
        if 7 <= len(digitos) <= 15:
            ext.advertencias.append("identificacion.dv: no se leyo; calculado a partir del NIT")
            return digitos, calcular_dv(digitos), min(conf, 0.7)
    return None, None, 0.0


def _responsabilidades(ext: _Extractor, pag: _Pagina) -> list[dict[str, str]]:
    et = pag.etiqueta(53)
    if et is None:
        return []
    fin = next((f.y0 for f in pag.frags if f.norma == "usuariosaduaneros"), et.y1 + 500)
    lineas = [
        f
        for f in pag.frags
        if et.y1 - 5 <= f.y0 < fin - 5 and f.etiqueta is None and f.x0 < ANCHO_BASE
    ]
    salida: dict[str, str] = {}
    confs = []
    for f in sorted(lineas, key=lambda f: (f.y0 // 25, f.x0)):
        partes = re.split(r"(?<!\d)(\d{2})\s*-\s*", f.texto)
        for codigo, descripcion in zip(partes[1::2], partes[2::2], strict=False):
            salida.setdefault(codigo, descripcion.strip().rstrip("-").strip())
            confs.append(f.conf)
    if confs:
        ext.confianza["responsabilidades"] = round(min(confs), 3)
    resultado = []
    for codigo, leida in sorted(salida.items()):
        if codigo in RESPONSABILIDADES:
            resultado.append({"codigo": codigo, "descripcion": RESPONSABILIDADES[codigo]})
        else:  # codigo fuera del catalogo local: se conserva el texto del OCR y se pide revision
            ext.advertencias.append(
                f"responsabilidades.{codigo}: codigo fuera del catalogo; revisar descripcion"
            )
            resultado.append({"codigo": codigo, "descripcion": leida})
    return resultado


def _fecha(
    ext: _Extractor, campo: str, frags: list[Frag], lectura: tuple[str, float] | None
) -> str | None:
    """Fecha AAAAMMDD en casillas: prefiere la lectura de zona; si no es valida, repara por confusion."""
    fuentes = [(lectura[0], lectura[1])] if lectura else []
    leido = "".join(limpiar_digitos(f.texto) for f in sorted(frags, key=lambda f: f.x0))
    fuentes.append((leido, min((f.conf for f in frags), default=0.0)))
    for digitos, conf in fuentes:
        iso, reparada = fecha_desde_digitos(digitos)
        if iso:
            ext.confianza[campo] = round(min(conf, 0.7) if reparada else conf, 3)
            if reparada:
                ext.advertencias.append(f"{campo}: corregida por validacion ({digitos} -> {iso})")
            return iso
    if leido:
        ext.advertencias.append(f"{campo}: no se pudo leer una fecha valida ({leido!r})")
        ext.confianza[campo] = 0.0
    return None


def _otras_actividades(ext: _Extractor, lectura: tuple[str, float] | None) -> list[dict[str, str]]:
    if not lectura:
        return []
    digitos, conf = lectura
    if len(digitos) % 4 != 0 or not digitos:
        ext.advertencias.append(
            f"actividades_economicas.otras: lectura incompleta ({digitos!r}); revisar"
        )
        ext.confianza["actividades_economicas.otras"] = 0.0
        return []
    ext.confianza["actividades_economicas.otras"] = round(conf, 3)
    return [
        {"ciiu": digitos[i : i + 4]}
        for i in range(0, len(digitos), 4)
        if ciiu_valido(digitos[i : i + 4])
    ]


def _representantes(ext: _Extractor, pag: _Pagina) -> list[dict[str, Any]]:
    salida = []
    for i in range(len([e for e in pag.etiquetas if e.etiqueta == 98])):

        def val(num: int, _i: int = i) -> list[Frag]:
            et = pag.etiqueta(num, _i)
            return pag.valores(et) if et else []

        repr_txt, repr_cod = _texto_y_codigo(ext, val(98), f"representantes.{i}.representacion")
        doc_txt, doc_cod = _texto_y_codigo(ext, val(100), f"representantes.{i}.tipo_documento")
        numero = ext.lectura(f"rep{i}_id")
        pasada1 = ext.digitos(val(101), f"representantes.{i}.numero_identificacion")
        ident = numero[0] if numero and numero[0] else pasada1
        ap1 = ext.texto(val(104), f"representantes.{i}.primer_apellido", None)
        nom1 = ext.texto(val(106), f"representantes.{i}.primer_nombre", None)
        if not (ident or ap1 or nom1):
            continue
        if numero and numero[0]:
            ext.confianza[f"representantes.{i}.numero_identificacion"] = round(numero[1], 3)
        if not doc_cod and doc_txt:
            doc_cod = next(
                (c for c, d in TIPOS_DOCUMENTO.items() if norm(d)[:8] == norm(doc_txt)[:8]), None
            )
        salida.append(
            {
                "representacion": {"codigo": repr_cod, "descripcion": repr_txt},
                "fecha_inicio": _fecha(
                    ext, f"representantes.{i}.fecha_inicio", val(99), ext.lectura(f"rep{i}_fecha")
                ),
                "tipo_documento": {
                    "codigo": doc_cod,
                    "descripcion": TIPOS_DOCUMENTO.get(doc_cod or "", doc_txt),
                },
                "numero_identificacion": ident or None,
                "primer_apellido": ap1,
                "segundo_apellido": ext.texto(
                    val(105), f"representantes.{i}.segundo_apellido", None
                ),
                "primer_nombre": nom1,
                "otros_nombres": ext.texto(val(107), f"representantes.{i}.otros_nombres", None),
            }
        )
    return salida


def _origen(paginas: list[_Pagina]) -> dict[str, Any]:
    todo = [f for p in paginas for f in p.frags]
    formulario = next((f.texto for f in todo if re.fullmatch(r"\d{12}", f.texto)), None)
    generado = None
    for f in todo:
        if m := re.search(
            r"(\d{2})-(\d{2})-(\d{4})\s*(\d{1,2}):(\d{2}):(\d{2})\s*(AM|PM)", f.texto
        ):
            d, mes, a, h, mi, s, ampm = m.groups()
            hora = int(h) % 12 + _MESES_PM[ampm]
            generado = f"{a}-{mes}-{d}T{hora:02d}:{mi}:{s}"
    concepto = None
    for p in paginas:
        if (et := p.etiqueta(2)) is not None and (vals := p.valores(et)):
            n = norm(" ".join(v.texto for v in vals))
            concepto = next(
                (
                    c
                    for pref, c in (
                        ("actualiz", "ACTUALIZACION"),
                        ("inscrip", "INSCRIPCION"),
                        ("cancel", "CANCELACION"),
                        ("suspens", "SUSPENSION"),
                        ("reactiv", "REACTIVACION"),
                    )
                    if n.startswith(pref)
                ),
                " ".join(v.texto for v in vals),
            )
    en_tramite = any(
        f.norma in {"tra", "tram", "tramite", "entramite", "documentosincosto"} for f in todo
    )
    return {
        "metodo_lectura": "OCR",
        "numero_formulario": formulario,
        "concepto": concepto,
        "fecha_generacion_pdf": generado,
        "documento_en_tramite": en_tramite,
        "advertencia": "Marca de agua 'EN TRAMITE': no es el RUT definitivo"
        if en_tramite
        else None,
    }


def interpretar(paginas: list[dict[str, Any]], leer_zonas: LeerZonas | None = None) -> ResultadoRut:
    ext = _Extractor(paginas, leer_zonas)
    if not any(
        "registrounicotributario" in f.norma for p in ext.paginas for f in p.frags
    ) and not any(p.etiqueta(35) and p.etiqueta(5) for p in ext.paginas):
        raise NoEsRutError("el documento no parece un formulario RUT de la DIAN")
    pag = ext.pagina_con(5) or ext.pagina_con(35)
    if pag is None:
        raise NoEsRutError("no se encontro la hoja principal del RUT (casillas 5 y 35)")
    rep = ext.pagina_con(98)

    def v(num: int, p: _Pagina = pag, alto: int = 130) -> list[Frag]:
        et = p.etiqueta(num)
        return p.valores(et, alto) if et else []

    # --- zonas para la segunda pasada (casillas de digitos)
    def zona(
        num: int,
        dx0: int,
        dx1: int,
        dy0: int,
        dy1: int,
        p: _Pagina = pag,
        indice: int = 0,
        id_: str = "",
    ) -> None:
        if (et := p.etiqueta(num, indice)) is not None:
            ext.pedir_zona(id_, p, (et.x0 + dx0, et.y1 + dy0, et.x0 + dx1, et.y1 + dy1))

    zona(
        5,
        0,
        int(0.33 * ANCHO_BASE) - (pag.etiqueta(5).x0 if pag.etiqueta(5) else 0),
        3,
        75,
        id_="nit",
    )
    zona(14, -220, -5, 3, 60, id_="seccional")
    zona(47, -15, 330, 2, 57, id_="act_principal_fecha")
    zona(49, -5, 380, 2, 57, id_="act_secundaria_fecha")
    if (e50 := pag.etiqueta(50)) and (e51 := pag.etiqueta(51)):
        ext.pedir_zona("otras", pag, (e50.x0 + 130, e50.y1 - 5, e51.x0 - 10, e50.y1 + 55))
    if rep is not None:
        for i, _ in enumerate(e for e in rep.etiquetas if e.etiqueta == 98):
            zona(99, 440, 900, 2, 60, rep, i, f"rep{i}_fecha")
            zona(101, -10, 590, 5, 58, rep, i, f"rep{i}_id")
    ext.resolver_zonas()

    # --- identificacion
    nit, dv, conf_nit = _nit_y_dv(ext, ext.digitos(v(5), "identificacion.nit"), ext.lectura("nit"))
    if nit and not any("dv:" in a for a in ext.advertencias) and calcular_dv(nit) == dv:
        conf_nit = max(conf_nit, 0.95)  # el DV leido coincide con el calculado: lectura validada
    ext.confianza["identificacion.nit"] = round(conf_nit, 3)
    tipo_txt = norm(" ".join(f.texto for f in v(24)))
    tipo = (
        "PERSONA_JURIDICA"
        if "juridica" in tipo_txt
        else "PERSONA_NATURAL"
        if "natural" in tipo_txt
        else None
    )
    seccional = next((f.texto for f in pag.frags if f.norma.startswith("impuestosde")), None)
    sec_cod = ext.lectura("seccional")
    pais, pais_cod = _texto_y_codigo(ext, v(38), "ubicacion.pais")
    depto, depto_cod = _texto_y_codigo(ext, v(39), "ubicacion.departamento")
    ciudad, mun_cod = _texto_y_codigo(ext, v(40), "ubicacion.ciudad")
    correo = ext.texto(v(42), "ubicacion.correo_electronico")
    act = {
        "principal": {
            "ciiu": ext.digitos(v(46, alto=70), "actividades_economicas.principal.ciiu") or None,
            "fecha_inicio": _fecha(
                ext,
                "actividades_economicas.principal.fecha_inicio",
                v(47, alto=70),
                ext.lectura("act_principal_fecha"),
            ),
        },
    }
    secundaria = ext.digitos(v(48, alto=70), "actividades_economicas.secundaria.ciiu")
    if secundaria:
        act["secundaria"] = {
            "ciiu": secundaria,
            "fecha_inicio": _fecha(
                ext,
                "actividades_economicas.secundaria.fecha_inicio",
                v(49, alto=70),
                ext.lectura("act_secundaria_fecha"),
            ),
        }
    act["otras"] = _otras_actividades(ext, ext.lectura("otras"))

    datos: dict[str, Any] = {
        "esquema_version": ESQUEMA_VERSION,
        "origen": _origen(ext.paginas),
        "identificacion": {
            "nit": nit,
            "dv": dv,
            "direccion_seccional": {
                "codigo": (sec_cod[0] if sec_cod else None),
                "nombre": seccional,
            },
            "tipo_contribuyente": tipo,
            "primer_apellido": ext.texto(v(31), "identificacion.primer_apellido", None),
            "segundo_apellido": ext.texto(v(32), "identificacion.segundo_apellido", None),
            "primer_nombre": ext.texto(v(33), "identificacion.primer_nombre", None),
            "otros_nombres": ext.texto(v(34), "identificacion.otros_nombres", None),
            "razon_social": ext.texto(v(35), "identificacion.razon_social"),
            "nombre_comercial": ext.texto(v(36), "identificacion.nombre_comercial"),
            "sigla": ext.texto(v(37), "identificacion.sigla"),
        },
        "ubicacion": {
            "pais": {"codigo": pais_cod, "nombre": pais},
            "departamento": {"codigo": depto_cod, "nombre": normalizar_lugar(depto)},
            "ciudad": normalizar_lugar(ciudad),
            "codigo_municipio": mun_cod,
            "direccion_principal": ext.texto(v(41), "ubicacion.direccion_principal"),
            "correo_electronico": correo.lower().replace(" ", "") if correo else None,
            "codigo_postal": ext.digitos(v(43), "ubicacion.codigo_postal") or None,
            "telefono_1": ext.digitos(v(44), "ubicacion.telefono_1") or None,
            "telefono_2": ext.digitos(v(45), "ubicacion.telefono_2") or None,
        },
        "actividades_economicas": act,
        "responsabilidades": _responsabilidades(ext, pag),
        "representantes": _representantes(ext, rep) if rep else [],
    }
    # Persona juridica: la razon social es obligatoria; persona natural: se compone con apellidos y nombres.
    ident = datos["identificacion"]
    if tipo == "PERSONA_NATURAL" and not ident["razon_social"]:
        ident["razon_social"] = " ".join(
            p
            for p in (
                ident["primer_nombre"],
                ident["otros_nombres"],
                ident["primer_apellido"],
                ident["segundo_apellido"],
            )
            if p
        )
    errores = validar(datos)
    bajas = sorted(k for k, c in ext.confianza.items() if c < UMBRAL_CONFIANZA)
    datos["validaciones"] = {
        "dv_nit_coincide": nit is not None
        and calcular_dv(nit) == dv
        and not any("dv:" in a for a in ext.advertencias),
        "campos_con_confianza_baja": bajas,
        "errores": errores,
    }
    datos["confianza"] = dict(sorted(ext.confianza.items()))
    if not nit or not ident["razon_social"]:
        estado = EstadoDigest.INVALIDO
        errores.append("no se pudo leer el NIT o la razon social")
    elif errores or bajas or ext.advertencias or datos["origen"]["documento_en_tramite"]:
        estado = EstadoDigest.REQUIERE_REVISION
    else:
        estado = EstadoDigest.OK
    return ResultadoRut(datos, estado, datos["confianza"], errores, ext.advertencias)


__all__ = [
    "Frag",
    "defaultdict",
    "espaciar",
    "fecha_desde_digitos",
    "interpretar",
    "limpiar_digitos",
    "norm",
]
