"""
Validacion de lo emitido: Siigo (proveedor de facturacion electronica) frente al ERP.

SOLO LECTURA: compara y reporta; no corrige, no crea ni anula nada en el ERP ni en Siigo. Las
diferencias las revisa el contador. Sin certeza no se asume (CLAUDE.md):
- un documento se empareja por CUFE/CUDE (si ambos lo traen) y, si no, por el numero normalizado
  (sin guiones ni espacios, mayusculas: `FST-354` == `FST354`);
- el estado ante la DIAN de Siigo (`stamp.status`) no esta enumerado en su documentacion: solo se
  reconoce como aceptado un texto que contenga "accept"/"acept"; cualquier otro valor se informa como
  `ESTADO_DIAN_REVISAR`, no como error;
- el `total` de Siigo puede venir neto de retenciones (la doc no lo aclara): se acepta que coincida con
  el total del ERP o con el total menos las retenciones del documento de Siigo;
- las notas debito NO existen en la API de Siigo: se cuentan las del ERP y se avisa, no se validan.
Las fuentes de Siigo llegan como registros (`dict`) del conector `services.conectores.siigo`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from apps.facturas.models import Factura, NotaCredito

TOLERANCIA = Decimal("1.00")  # pesos: redondeos entre sistemas

COINCIDE = "COINCIDE"
DIFERENCIA = "DIFERENCIA"
SOLO_EN_SIIGO = "SOLO_EN_SIIGO"
SOLO_EN_ERP = "SOLO_EN_ERP"


@dataclass
class Linea:
    tipo: str  # FACTURA | NOTA_CREDITO
    resultado: str  # COINCIDE | DIFERENCIA | SOLO_EN_SIIGO | SOLO_EN_ERP
    numero_siigo: str | None = None
    numero_erp: str | None = None
    diferencias: list[str] = field(default_factory=list)  # campos que no cuadran
    detalle: list[str] = field(default_factory=list)


@dataclass
class InformeValidacion:
    desde: date
    hasta: date
    lineas: list[Linea] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def conteo(self, resultado: str, tipo: str | None = None) -> int:
        return sum(
            1
            for ln in self.lineas
            if ln.resultado == resultado and (tipo is None or ln.tipo == tipo)
        )

    @property
    def sin_diferencias(self) -> bool:
        return all(ln.resultado == COINCIDE for ln in self.lineas)


def normalizar_numero(valor: Any) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(valor or "")).upper()


def _nit(valor: Any) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def _mismo_nit(a: str, b: str) -> bool:
    """Iguales, o uno es el otro con digito de verificacion (un digito mas)."""
    a, b = _nit(a), _nit(b)
    if not a or not b:
        return False
    if a == b:
        return True
    corto, largo = sorted((a, b), key=len)
    return len(largo) - len(corto) == 1 and largo.startswith(corto)


def _dec(valor: Any) -> Decimal | None:
    if valor is None or valor == "":
        return None
    try:
        return Decimal(str(valor))
    except Exception:
        return None


def _iva_siigo(registro: dict[str, Any]) -> Decimal | None:
    """Suma de impuestos de los items cuyo nombre o tipo contiene IVA; None si no hay ninguno."""
    total, hubo = Decimal("0"), False
    for item in registro.get("items") or []:
        for imp in item.get("taxes") or []:
            etiqueta = f"{imp.get('name', '')} {imp.get('type', '')}".upper()
            valor = _dec(imp.get("value"))
            if "IVA" in etiqueta and valor is not None:
                total += valor
                hubo = True
    return total if hubo else None


def _retenciones_siigo(registro: dict[str, Any]) -> Decimal:
    return sum(
        (_dec(r.get("value")) or Decimal("0") for r in registro.get("retentions") or []),
        Decimal("0"),
    )


def _aceptado(texto: Any) -> bool | None:
    """True/False si el texto es reconocible; None si no se sabe (no se asume)."""
    t = str(texto or "").strip().lower()
    if not t:
        return None
    if "accept" in t or "acept" in t:
        return True
    if "reject" in t or "rechaz" in t or "error" in t:
        return False
    return None


def registros_desde_documentos(documentos: Iterable[Any]) -> list[dict[str, Any]]:
    """Convierte los `ReceivedDocument` del conector de Siigo en registros `{tipo, ...json de Siigo}`."""
    salida: list[dict[str, Any]] = []
    for doc in documentos:
        meta = getattr(doc, "metadata", {}) or {}
        if meta.get("conector") != "siigo.api":
            continue
        datos = json.loads(doc.content)
        datos["_tipo"] = meta.get("tipo")
        salida.append(datos)
    return salida


def _comparar(
    registro: dict[str, Any],
    erp_numero: str,
    erp_cufe: str | None,
    erp_fecha: date,
    erp_nit: str,
    erp_total: Decimal,
    erp_iva: Decimal | None,
    erp_aceptado: bool,
    linea: Linea,
) -> None:
    sello = registro.get("stamp") or {}
    cufe_s = sello.get("cufe") or sello.get("cude")
    if cufe_s and erp_cufe and str(cufe_s).lower() != str(erp_cufe).lower():
        linea.diferencias.append("cufe")
        linea.detalle.append(f"CUFE/CUDE: Siigo {cufe_s} / ERP {erp_cufe}")
    fecha_s = str(registro.get("date") or "")[:10]
    if fecha_s and fecha_s != erp_fecha.isoformat():
        linea.diferencias.append("fecha")
        linea.detalle.append(f"Fecha: Siigo {fecha_s} / ERP {erp_fecha.isoformat()}")
    nit_s = (registro.get("customer") or {}).get("identification")
    if nit_s and not _mismo_nit(nit_s, erp_nit):
        linea.diferencias.append("nit_cliente")
        linea.detalle.append(f"NIT cliente: Siigo {_nit(nit_s)} / ERP {_nit(erp_nit)}")
    total_s = _dec(registro.get("total"))
    if total_s is not None:
        neto = erp_total - _retenciones_siigo(registro)
        if abs(total_s - erp_total) > TOLERANCIA and abs(total_s - neto) > TOLERANCIA:
            linea.diferencias.append("total")
            linea.detalle.append(f"Total: Siigo {total_s} / ERP {erp_total}")
    iva_s = _iva_siigo(registro)
    if iva_s is not None and erp_iva is not None and abs(iva_s - erp_iva) > TOLERANCIA:
        linea.diferencias.append("iva")
        linea.detalle.append(f"IVA: Siigo {iva_s} / ERP {erp_iva}")
    estado_s = _aceptado(sello.get("status"))
    if estado_s is None and sello.get("status"):
        linea.diferencias.append("estado_dian_revisar")
        linea.detalle.append(
            f"Estado DIAN en Siigo ({sello.get('status')}) no reconocido: revisar a mano."
        )
    elif estado_s is not None and estado_s != erp_aceptado:
        linea.diferencias.append("estado_dian")
        linea.detalle.append(
            f"Estado DIAN: Siigo {'aceptado' if estado_s else 'no aceptado'} / "
            f"ERP {'aceptado' if erp_aceptado else 'no aceptado'}"
        )


def validar_contra_siigo(
    registros: Iterable[dict[str, Any]], desde: date, hasta: date
) -> InformeValidacion:
    """Compara los registros de Siigo del periodo con las ventas y notas credito del ERP."""
    informe = InformeValidacion(desde=desde, hasta=hasta)
    todos = list(registros)
    facturas_s = [r for r in todos if r.get("_tipo") == "FACTURA"]
    notas_s = [r for r in todos if r.get("_tipo") == "NOTA_CREDITO"]

    erp_f = list(
        Factura.objects.filter(
            naturaleza=Factura.Naturaleza.VENTA,
            tipo=Factura.TipoFactura.FE,
            fecha_emision__date__range=(desde, hasta),
        )
    )
    por_cufe = {f.cufe.lower(): f for f in erp_f if f.cufe}
    por_numero = {normalizar_numero(f.numero): f for f in erp_f}
    usadas: set[int] = set()
    for r in facturas_s:
        cufe_s = ((r.get("stamp") or {}).get("cufe") or "").lower()
        f = por_cufe.get(cufe_s) or por_numero.get(normalizar_numero(r.get("name")))
        linea = Linea("FACTURA", COINCIDE, numero_siigo=r.get("name"))
        if f is None:
            linea.resultado = SOLO_EN_SIIGO
            linea.detalle.append("Factura de Siigo que no esta en el ERP en ese periodo.")
        else:
            usadas.add(f.pk)
            linea.numero_erp = f.numero
            _comparar(
                r,
                f.numero,
                f.cufe,
                f.fecha_emision.date(),
                f.receptor_nit,
                f.total,
                f.iva_xml if f.iva_xml is not None else f.impuestos,
                f.estado == Factura.Estado.ACEPTADA
                or (f.estado == Factura.Estado.ANULADA and hasattr(f, "nota_credito")),
                linea,
            )
            if linea.diferencias:
                linea.resultado = DIFERENCIA
        informe.lineas.append(linea)
    for f in erp_f:
        if f.pk not in usadas and f.estado != Factura.Estado.BORRADOR:
            informe.lineas.append(
                Linea(
                    "FACTURA",
                    SOLO_EN_ERP,
                    numero_erp=f.numero,
                    detalle=["Factura del ERP que Siigo no devolvio en ese periodo."],
                )
            )

    erp_n = list(
        NotaCredito.objects.filter(fecha_emision__date__range=(desde, hasta)).select_related(
            "factura"
        )
    )
    n_cude = {n.cude.lower(): n for n in erp_n if n.cude}
    n_num = {normalizar_numero(n.numero): n for n in erp_n}
    usadas_n: set[int] = set()
    for r in notas_s:
        cude_s = (
            (r.get("stamp") or {}).get("cude") or (r.get("stamp") or {}).get("cufe") or ""
        ).lower()
        n = n_cude.get(cude_s) or n_num.get(normalizar_numero(r.get("name")))
        linea = Linea("NOTA_CREDITO", COINCIDE, numero_siigo=r.get("name"))
        if n is None:
            linea.resultado = SOLO_EN_SIIGO
            linea.detalle.append("Nota credito de Siigo que no esta en el ERP en ese periodo.")
        else:
            usadas_n.add(n.pk)
            linea.numero_erp = n.numero
            _comparar(
                r,
                n.numero,
                n.cude,
                n.fecha_emision.date(),
                n.factura.receptor_nit,
                n.total,
                n.impuestos,
                True,  # una NC guardada en el ERP es una NC emitida; el estado DIAN no se contrasta
                linea,
            )
            ref_s = normalizar_numero((r.get("invoice") or {}).get("name"))
            ref_e = normalizar_numero(n.ref_factura_numero or n.factura.numero)
            if ref_s and ref_e and ref_s != ref_e:
                linea.diferencias.append("factura_afectada")
                linea.detalle.append(f"Factura afectada: Siigo {ref_s} / ERP {ref_e}")
            if linea.diferencias:
                linea.resultado = DIFERENCIA
        informe.lineas.append(linea)
    for n in erp_n:
        if n.pk not in usadas_n:
            informe.lineas.append(
                Linea(
                    "NOTA_CREDITO",
                    SOLO_EN_ERP,
                    numero_erp=n.numero,
                    detalle=["Nota credito del ERP que Siigo no devolvio en ese periodo."],
                )
            )

    notas_debito = Factura.objects.filter(
        naturaleza=Factura.Naturaleza.VENTA,
        tipo=Factura.TipoFactura.ND,
        fecha_emision__date__range=(desde, hasta),
    ).count()
    informe.avisos.append(
        f"Notas debito en el ERP en el periodo: {notas_debito}. La API de Siigo no las expone: "
        "validelas por la DIAN o el portal."
    )
    if not todos:
        informe.avisos.append("Siigo no devolvio documentos: no se valido nada.")
    return informe
